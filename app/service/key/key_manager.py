import asyncio
import time
from itertools import cycle
from typing import Dict, List, Optional, Set, Tuple, Union

from app.config.config import settings
from app.exception.upstream import UpstreamApiError
from app.log.logger import get_key_manager_logger
from app.utils.helpers import redact_key_for_logging

logger = get_key_manager_logger()


class KeyManager:
    def __init__(self, api_keys: list, vertex_api_keys: list):
        self.api_keys = api_keys
        self.vertex_api_keys = vertex_api_keys
        self.key_cycle = cycle(api_keys)
        self.vertex_key_cycle = cycle(vertex_api_keys)
        self.key_cycle_lock = asyncio.Lock()
        self.vertex_key_cycle_lock = asyncio.Lock()
        self.failure_count_lock = asyncio.Lock()
        self.vertex_failure_count_lock = asyncio.Lock()
        self.key_failure_counts: Dict[str, int] = {key: 0 for key in api_keys}
        self.vertex_key_failure_counts: Dict[str, int] = {
            key: 0 for key in vertex_api_keys
        }
        self.key_cooldowns: Dict[str, float] = {}
        self.vertex_key_cooldowns: Dict[str, float] = {}
        self.disabled_keys: Set[str] = set()
        self.disabled_vertex_keys: Set[str] = set()
        self.MAX_FAILURES = settings.MAX_FAILURES
        self.paid_key = settings.PAID_KEY
        self.key_routing_strategy = settings.KEY_ROUTING_STRATEGY
        self.api_key_weights = dict(settings.API_KEY_WEIGHTS)
        self.current_sticky_key = api_keys[0] if api_keys else ""
        self.current_sticky_vertex_key = (
            vertex_api_keys[0] if vertex_api_keys else ""
        )
        self.weighted_current_weights: Dict[str, int] = {}
        self.vertex_weighted_current_weights: Dict[str, int] = {}

    async def get_paid_key(self) -> str:
        return self.paid_key

    async def get_next_key(self) -> str:
        """获取下一个API key"""
        async with self.key_cycle_lock:
            if not self.api_keys:
                return ""
            if self.key_routing_strategy == "weighted":
                return self._select_weighted_key(
                    self.api_keys, self.weighted_current_weights
                )
            if self.key_routing_strategy == "single_key_exhausted":
                if self.current_sticky_key not in self.api_keys:
                    self.current_sticky_key = self.api_keys[0]
                return self.current_sticky_key
            return next(self.key_cycle)

    async def get_next_vertex_key(self) -> str:
        """获取下一个 Vertex Express API key"""
        async with self.vertex_key_cycle_lock:
            if not self.vertex_api_keys:
                return ""
            if self.key_routing_strategy == "weighted":
                return self._select_weighted_key(
                    self.vertex_api_keys,
                    self.vertex_weighted_current_weights,
                )
            if self.key_routing_strategy == "single_key_exhausted":
                if self.current_sticky_vertex_key not in self.vertex_api_keys:
                    self.current_sticky_vertex_key = self.vertex_api_keys[0]
                return self.current_sticky_vertex_key
            return next(self.vertex_key_cycle)

    def _get_key_weight(self, key: str) -> int:
        """Return a bounded positive weight for weighted routing."""
        return max(1, min(int(self.api_key_weights.get(key, 1)), 1000))

    def _select_weighted_key(
        self, candidates: List[str], current_weights: Dict[str, int]
    ) -> str:
        """Select a key with smooth weighted round-robin."""
        if not candidates:
            return ""
        total_weight = 0
        for key in candidates:
            weight = self._get_key_weight(key)
            current_weights[key] = current_weights.get(key, 0) + weight
            total_weight += weight
        selected_key = max(candidates, key=lambda key: current_weights[key])
        current_weights[selected_key] -= total_weight
        return selected_key

    def _filter_valid_keys(
        self,
        keys: List[str],
        failure_counts: Dict[str, int],
        disabled_keys: Set[str],
        cooldowns: Dict[str, float],
    ) -> List[str]:
        """Filter healthy keys while the matching failure-count lock is held."""
        now = time.time()
        return [
            key
            for key in keys
            if key in failure_counts
            and failure_counts[key] < self.MAX_FAILURES
            and key not in disabled_keys
            and cooldowns.get(key, 0) <= now
        ]

    async def _select_next_working_key(
        self,
        keys: List[str],
        key_cycle,
        failure_counts: Dict[str, int],
        disabled_keys: Set[str],
        cooldowns: Dict[str, float],
        failure_lock: asyncio.Lock,
        current_sticky_key: str,
        weighted_current_weights: Dict[str, int],
    ) -> Tuple[str, str]:
        """Select a healthy key; the caller must hold the matching cycle lock."""
        async with failure_lock:
            valid_keys = self._filter_valid_keys(
                keys, failure_counts, disabled_keys, cooldowns
            )
        if not valid_keys:
            return "", current_sticky_key

        if self.key_routing_strategy == "single_key_exhausted":
            if current_sticky_key in valid_keys:
                return current_sticky_key, current_sticky_key
            start_index = (
                keys.index(current_sticky_key) + 1
                if current_sticky_key in keys
                else 0
            )
            for offset in range(len(keys)):
                candidate = keys[(start_index + offset) % len(keys)]
                if candidate in valid_keys:
                    return candidate, candidate

        if self.key_routing_strategy == "weighted":
            return (
                self._select_weighted_key(
                    valid_keys, weighted_current_weights
                ),
                current_sticky_key,
            )

        valid_key_set = set(valid_keys)
        for _ in range(len(keys)):
            candidate = next(key_cycle)
            if candidate in valid_key_set:
                return candidate, current_sticky_key
        return "", current_sticky_key

    async def is_key_valid(self, key: str) -> bool:
        """检查key是否有效"""
        async with self.failure_count_lock:
            if key not in self.key_failure_counts or key in self.disabled_keys:
                return False
            if self.key_failure_counts[key] >= self.MAX_FAILURES:
                return False
            return self.key_cooldowns.get(key, 0) <= time.time()

    async def is_vertex_key_valid(self, key: str) -> bool:
        """检查 Vertex key 是否有效"""
        async with self.vertex_failure_count_lock:
            if (
                key not in self.vertex_key_failure_counts
                or key in self.disabled_vertex_keys
            ):
                return False
            if self.vertex_key_failure_counts[key] >= self.MAX_FAILURES:
                return False
            return self.vertex_key_cooldowns.get(key, 0) <= time.time()

    async def reset_failure_counts(self):
        """重置所有key的失败计数"""
        async with self.failure_count_lock:
            for key in self.key_failure_counts:
                self.key_failure_counts[key] = 0
            self.key_cooldowns.clear()
            self.disabled_keys.clear()

    async def reset_vertex_failure_counts(self):
        """重置所有 Vertex key 的失败计数"""
        async with self.vertex_failure_count_lock:
            for key in self.vertex_key_failure_counts:
                self.vertex_key_failure_counts[key] = 0
            self.vertex_key_cooldowns.clear()
            self.disabled_vertex_keys.clear()

    async def reset_key_failure_count(self, key: str) -> bool:
        """重置指定key的失败计数"""
        async with self.failure_count_lock:
            if key in self.key_failure_counts:
                self.key_failure_counts[key] = 0
                self.key_cooldowns.pop(key, None)
                self.disabled_keys.discard(key)
                logger.info(f"Reset failure count for key: {redact_key_for_logging(key)}")
                return True
            logger.warning(
                "Attempt to reset failure count for non-existent key: %s",
                redact_key_for_logging(key),
            )
            return False

    async def reset_vertex_key_failure_count(self, key: str) -> bool:
        """重置指定 Vertex key 的失败计数"""
        async with self.vertex_failure_count_lock:
            if key in self.vertex_key_failure_counts:
                self.vertex_key_failure_counts[key] = 0
                self.vertex_key_cooldowns.pop(key, None)
                self.disabled_vertex_keys.discard(key)
                logger.info(f"Reset failure count for Vertex key: {redact_key_for_logging(key)}")
                return True
            logger.warning(
                "Attempt to reset failure count for non-existent Vertex key: %s",
                redact_key_for_logging(key),
            )
            return False

    async def get_next_working_key(self) -> str:
        """获取下一可用的API key"""
        if not self.api_keys:
            return ""
        async with self.key_cycle_lock:
            selected_key, self.current_sticky_key = (
                await self._select_next_working_key(
                    self.api_keys,
                    self.key_cycle,
                    self.key_failure_counts,
                    self.disabled_keys,
                    self.key_cooldowns,
                    self.failure_count_lock,
                    self.current_sticky_key,
                    self.weighted_current_weights,
                )
            )
            return selected_key

    async def get_next_working_vertex_key(self) -> str:
        """获取下一可用的 Vertex Express API key"""
        if not self.vertex_api_keys:
            return ""
        async with self.vertex_key_cycle_lock:
            selected_key, self.current_sticky_vertex_key = (
                await self._select_next_working_key(
                    self.vertex_api_keys,
                    self.vertex_key_cycle,
                    self.vertex_key_failure_counts,
                    self.disabled_vertex_keys,
                    self.vertex_key_cooldowns,
                    self.vertex_failure_count_lock,
                    self.current_sticky_vertex_key,
                    self.vertex_weighted_current_weights,
                )
            )
            return selected_key

    async def handle_api_failure(
        self,
        api_key: str,
        retries: int,
        error: Optional[Exception] = None,
    ) -> str:
        """处理API调用失败"""
        async with self.failure_count_lock:
            if api_key not in self.key_failure_counts:
                return ""

            now = time.time()
            status_code = error.status_code if isinstance(error, UpstreamApiError) else None
            if status_code in {401, 403}:
                self.disabled_keys.add(api_key)
                self.key_failure_counts[api_key] = self.MAX_FAILURES
                logger.warning(
                    "API key %s was disabled after authentication error %s",
                    redact_key_for_logging(api_key),
                    status_code,
                )
            elif status_code == 429:
                retry_after = error.retry_after_seconds if isinstance(error, UpstreamApiError) else None
                cooldown = retry_after or settings.KEY_COOLDOWN_SECONDS
                self.key_cooldowns[api_key] = now + max(1.0, cooldown)
                logger.warning(
                    "API key %s is cooling down for %.1f seconds after rate limiting",
                    redact_key_for_logging(api_key),
                    cooldown,
                )
            elif status_code == 0 or (status_code is not None and status_code >= 500):
                self.key_cooldowns[api_key] = (
                    now + settings.KEY_SERVER_ERROR_COOLDOWN_SECONDS
                )
            elif status_code is not None:
                logger.info(
                    "Not penalizing API key %s for non-retryable error %s",
                    redact_key_for_logging(api_key),
                    status_code,
                )
                return ""
            else:
                self.key_failure_counts[api_key] += 1
                if self.key_failure_counts[api_key] >= self.MAX_FAILURES:
                    self.disabled_keys.add(api_key)
                    logger.warning(
                        f"API key {redact_key_for_logging(api_key)} has failed {self.MAX_FAILURES} times"
                    )
        if retries < settings.MAX_RETRIES:
            return await self.get_next_working_key()
        return ""

    async def handle_vertex_api_failure(
        self,
        api_key: str,
        retries: int,
        error: Optional[Exception] = None,
    ) -> str:
        """处理 Vertex Express API 调用失败"""
        async with self.vertex_failure_count_lock:
            if api_key not in self.vertex_key_failure_counts:
                return ""
            status_code = error.status_code if isinstance(error, UpstreamApiError) else None
            if status_code in {401, 403}:
                self.disabled_vertex_keys.add(api_key)
                self.vertex_key_failure_counts[api_key] = self.MAX_FAILURES
                logger.warning(
                    "Vertex API key %s was disabled after authentication error %s",
                    redact_key_for_logging(api_key),
                    status_code,
                )
            elif status_code == 429:
                retry_after = (
                    error.retry_after_seconds
                    if isinstance(error, UpstreamApiError)
                    else None
                )
                cooldown = retry_after or settings.KEY_COOLDOWN_SECONDS
                self.vertex_key_cooldowns[api_key] = (
                    time.time() + max(1.0, cooldown)
                )
                logger.warning(
                    "Vertex API key %s is cooling down for %.1f seconds after rate limiting",
                    redact_key_for_logging(api_key),
                    cooldown,
                )
            elif status_code == 0 or (status_code is not None and status_code >= 500):
                self.vertex_key_cooldowns[api_key] = (
                    time.time() + settings.KEY_SERVER_ERROR_COOLDOWN_SECONDS
                )
            elif status_code is not None:
                logger.info(
                    "Not penalizing Vertex API key %s for non-retryable error %s",
                    redact_key_for_logging(api_key),
                    status_code,
                )
                return ""
            else:
                self.vertex_key_failure_counts[api_key] += 1
                if self.vertex_key_failure_counts[api_key] >= self.MAX_FAILURES:
                    self.disabled_vertex_keys.add(api_key)
                    logger.warning(
                        "Vertex API key %s has failed %s times",
                        redact_key_for_logging(api_key),
                        self.MAX_FAILURES,
                    )

        if retries < settings.MAX_RETRIES:
            return await self.get_next_working_vertex_key()
        return ""

    def get_fail_count(self, key: str) -> int:
        """获取指定密钥的失败次数"""
        return self.key_failure_counts.get(key, 0)

    def get_vertex_fail_count(self, key: str) -> int:
        """获取指定 Vertex 密钥的失败次数"""
        return self.vertex_key_failure_counts.get(key, 0)

    async def get_all_keys_with_fail_count(self) -> dict:
        """获取所有API key及其失败次数"""
        all_keys = {}
        now = time.time()
        async with self.failure_count_lock:
            for key in self.api_keys:
                all_keys[key] = self.key_failure_counts.get(key, 0)

            valid_keys = {
                key: fail_count
                for key, fail_count in all_keys.items()
                if fail_count < self.MAX_FAILURES
                and key not in self.disabled_keys
                and self.key_cooldowns.get(key, 0) <= now
            }
            invalid_keys = {
                key: fail_count
                for key, fail_count in all_keys.items()
                if key not in valid_keys
            }

        return {"valid_keys": valid_keys, "invalid_keys": invalid_keys, "all_keys": all_keys}

    async def get_keys_by_status(self) -> dict:
        """获取分类后的API key列表，包括失败次数"""
        valid_keys = {}
        invalid_keys = {}
        now = time.time()

        async with self.failure_count_lock:
            for key in self.api_keys:
                fail_count = self.key_failure_counts[key]
                if (
                    fail_count < self.MAX_FAILURES
                    and key not in self.disabled_keys
                    and self.key_cooldowns.get(key, 0) <= now
                ):
                    valid_keys[key] = fail_count
                else:
                    invalid_keys[key] = fail_count

        return {"valid_keys": valid_keys, "invalid_keys": invalid_keys}

    async def get_vertex_keys_by_status(self) -> dict:
        """获取分类后的 Vertex Express API key 列表，包括失败次数"""
        valid_keys = {}
        invalid_keys = {}
        now = time.time()

        async with self.vertex_failure_count_lock:
            for key in self.vertex_api_keys:
                fail_count = self.vertex_key_failure_counts[key]
                if (
                    fail_count < self.MAX_FAILURES
                    and key not in self.disabled_vertex_keys
                    and self.vertex_key_cooldowns.get(key, 0) <= now
                ):
                    valid_keys[key] = fail_count
                else:
                    invalid_keys[key] = fail_count
        return {"valid_keys": valid_keys, "invalid_keys": invalid_keys}

_singleton_instance = None
_singleton_lock = asyncio.Lock()
_preserved_failure_counts: Union[Dict[str, int], None] = None
_preserved_vertex_failure_counts: Union[Dict[str, int], None] = None
_preserved_key_cooldowns: Union[Dict[str, float], None] = None
_preserved_vertex_key_cooldowns: Union[Dict[str, float], None] = None
_preserved_disabled_keys: Union[Set[str], None] = None
_preserved_disabled_vertex_keys: Union[Set[str], None] = None
_preserved_old_api_keys_for_reset: Union[list, None] = None
_preserved_vertex_old_api_keys_for_reset: Union[list, None] = None
_preserved_next_key_in_cycle: Union[str, None] = None
_preserved_vertex_next_key_in_cycle: Union[str, None] = None


async def get_key_manager_instance(
    api_keys: list = None, vertex_api_keys: list = None
) -> KeyManager:
    """
    获取 KeyManager 单例实例。

    如果尚未创建实例，将使用提供的 api_keys,vertex_api_keys 初始化 KeyManager。
    如果已创建实例，则忽略 api_keys 参数，返回现有单例。
    如果在重置后调用，会尝试恢复之前的状态（失败计数、循环位置）。
    """
    global _singleton_instance, _preserved_failure_counts, _preserved_vertex_failure_counts, _preserved_key_cooldowns, _preserved_vertex_key_cooldowns, _preserved_disabled_keys, _preserved_disabled_vertex_keys, _preserved_old_api_keys_for_reset, _preserved_vertex_old_api_keys_for_reset, _preserved_next_key_in_cycle, _preserved_vertex_next_key_in_cycle

    async with _singleton_lock:
        if _singleton_instance is None:
            if api_keys is None:
                raise ValueError(
                    "API keys are required to initialize or re-initialize the KeyManager instance."
                )
            if vertex_api_keys is None:
                raise ValueError(
                    "Vertex Express API keys are required to initialize or re-initialize the KeyManager instance."
                )

            if not api_keys:
                logger.warning(
                    "Initializing KeyManager with an empty list of API keys."
                )
            if not vertex_api_keys:
                logger.warning(
                    "Initializing KeyManager with an empty list of Vertex Express API keys."
                )

            _singleton_instance = KeyManager(api_keys, vertex_api_keys)
            logger.info(
                f"KeyManager instance created/re-created with {len(api_keys)} API keys and {len(vertex_api_keys)} Vertex Express API keys."
            )

            # 1. 恢复失败计数
            if _preserved_failure_counts:
                current_failure_counts = {
                    key: 0 for key in _singleton_instance.api_keys
                }
                for key, count in _preserved_failure_counts.items():
                    if key in current_failure_counts:
                        current_failure_counts[key] = count
                _singleton_instance.key_failure_counts = current_failure_counts
                logger.info("Inherited failure counts for applicable keys.")
            _preserved_failure_counts = None

            if _preserved_key_cooldowns is not None:
                now = time.time()
                _singleton_instance.key_cooldowns = {
                    key: cooldown_until
                    for key, cooldown_until in _preserved_key_cooldowns.items()
                    if key in _singleton_instance.api_keys and cooldown_until > now
                }
                logger.info("Inherited active cooldowns for applicable keys.")
            _preserved_key_cooldowns = None

            if _preserved_disabled_keys is not None:
                _singleton_instance.disabled_keys = {
                    key
                    for key in _preserved_disabled_keys
                    if key in _singleton_instance.api_keys
                }
                logger.info("Inherited disabled state for applicable keys.")
            _preserved_disabled_keys = None

            if _preserved_vertex_failure_counts:
                current_vertex_failure_counts = {
                    key: 0 for key in _singleton_instance.vertex_api_keys
                }
                for key, count in _preserved_vertex_failure_counts.items():
                    if key in current_vertex_failure_counts:
                        current_vertex_failure_counts[key] = count
                _singleton_instance.vertex_key_failure_counts = (
                    current_vertex_failure_counts
                )
                logger.info("Inherited failure counts for applicable Vertex keys.")
            _preserved_vertex_failure_counts = None

            if _preserved_vertex_key_cooldowns is not None:
                now = time.time()
                _singleton_instance.vertex_key_cooldowns = {
                    key: cooldown_until
                    for key, cooldown_until in _preserved_vertex_key_cooldowns.items()
                    if key in _singleton_instance.vertex_api_keys
                    and cooldown_until > now
                }
                logger.info("Inherited active cooldowns for applicable Vertex keys.")
            _preserved_vertex_key_cooldowns = None

            if _preserved_disabled_vertex_keys is not None:
                _singleton_instance.disabled_vertex_keys = {
                    key
                    for key in _preserved_disabled_vertex_keys
                    if key in _singleton_instance.vertex_api_keys
                }
                logger.info("Inherited disabled state for applicable Vertex keys.")
            _preserved_disabled_vertex_keys = None

            # 2. 调整 key_cycle 的起始点
            start_key_for_new_cycle = None
            if (
                _preserved_old_api_keys_for_reset
                and _preserved_next_key_in_cycle
                and _singleton_instance.api_keys
            ):
                try:
                    start_idx_in_old = _preserved_old_api_keys_for_reset.index(
                        _preserved_next_key_in_cycle
                    )

                    for i in range(len(_preserved_old_api_keys_for_reset)):
                        current_old_key_idx = (start_idx_in_old + i) % len(
                            _preserved_old_api_keys_for_reset
                        )
                        key_candidate = _preserved_old_api_keys_for_reset[
                            current_old_key_idx
                        ]
                        if key_candidate in _singleton_instance.api_keys:
                            start_key_for_new_cycle = key_candidate
                            break
                except ValueError:
                    logger.warning(
                        f"Preserved next key '{_preserved_next_key_in_cycle}' not found in preserved old API keys. "
                        "New cycle will start from the beginning of the new list."
                    )
                except Exception as e:
                    logger.error(
                        f"Error determining start key for new cycle from preserved state: {e}. "
                        "New cycle will start from the beginning."
                    )

            if start_key_for_new_cycle and _singleton_instance.api_keys:
                try:
                    target_idx = _singleton_instance.api_keys.index(
                        start_key_for_new_cycle
                    )
                    for _ in range(target_idx):
                        next(_singleton_instance.key_cycle)
                    if (
                        _singleton_instance.key_routing_strategy
                        == "single_key_exhausted"
                    ):
                        _singleton_instance.current_sticky_key = (
                            start_key_for_new_cycle
                        )
                    logger.info(
                        f"Key cycle in new instance advanced. Next call to get_next_key() will yield: {start_key_for_new_cycle}"
                    )
                except ValueError:
                    logger.warning(
                        f"Determined start key '{start_key_for_new_cycle}' not found in new API keys during cycle advancement. "
                        "New cycle will start from the beginning."
                    )
                except StopIteration:
                    logger.error(
                        "StopIteration while advancing key cycle, implies empty new API key list previously missed."
                    )
                except Exception as e:
                    logger.error(
                        f"Error advancing new key cycle: {e}. Cycle will start from beginning."
                    )
            else:
                if _singleton_instance.api_keys:
                    logger.info(
                        "New key cycle will start from the beginning of the new API key list (no specific start key determined or needed)."
                    )
                else:
                    logger.info(
                        "New key cycle not applicable as the new API key list is empty."
                    )

            # 清理所有保存的状态
            _preserved_old_api_keys_for_reset = None
            _preserved_next_key_in_cycle = None

            # 3. 调整 vertex_key_cycle 的起始点
            start_key_for_new_vertex_cycle = None
            if (
                _preserved_vertex_old_api_keys_for_reset
                and _preserved_vertex_next_key_in_cycle
                and _singleton_instance.vertex_api_keys
            ):
                try:
                    start_idx_in_old = _preserved_vertex_old_api_keys_for_reset.index(
                        _preserved_vertex_next_key_in_cycle
                    )

                    for i in range(len(_preserved_vertex_old_api_keys_for_reset)):
                        current_old_key_idx = (start_idx_in_old + i) % len(
                            _preserved_vertex_old_api_keys_for_reset
                        )
                        key_candidate = _preserved_vertex_old_api_keys_for_reset[
                            current_old_key_idx
                        ]
                        if key_candidate in _singleton_instance.vertex_api_keys:
                            start_key_for_new_vertex_cycle = key_candidate
                            break
                except ValueError:
                    logger.warning(
                        f"Preserved next key '{_preserved_vertex_next_key_in_cycle}' not found in preserved old Vertex Express API keys. "
                        "New cycle will start from the beginning of the new list."
                    )
                except Exception as e:
                    logger.error(
                        f"Error determining start key for new Vertex key cycle from preserved state: {e}. "
                        "New cycle will start from the beginning."
                    )

            if start_key_for_new_vertex_cycle and _singleton_instance.vertex_api_keys:
                try:
                    target_idx = _singleton_instance.vertex_api_keys.index(
                        start_key_for_new_vertex_cycle
                    )
                    for _ in range(target_idx):
                        next(_singleton_instance.vertex_key_cycle)
                    if (
                        _singleton_instance.key_routing_strategy
                        == "single_key_exhausted"
                    ):
                        _singleton_instance.current_sticky_vertex_key = (
                            start_key_for_new_vertex_cycle
                        )
                    logger.info(
                        f"Vertex key cycle in new instance advanced. Next call to get_next_vertex_key() will yield: {start_key_for_new_vertex_cycle}"
                    )
                except ValueError:
                    logger.warning(
                        f"Determined start key '{start_key_for_new_vertex_cycle}' not found in new Vertex Express API keys during cycle advancement. "
                        "New cycle will start from the beginning."
                    )
                except StopIteration:
                    logger.error(
                        "StopIteration while advancing Vertex key cycle, implies empty new Vertex Express API key list previously missed."
                    )
                except Exception as e:
                    logger.error(
                        f"Error advancing new Vertex key cycle: {e}. Cycle will start from beginning."
                    )
            else:
                if _singleton_instance.vertex_api_keys:
                    logger.info(
                        "New Vertex key cycle will start from the beginning of the new Vertex Express API key list (no specific start key determined or needed)."
                    )
                else:
                    logger.info(
                        "New Vertex key cycle not applicable as the new Vertex Express API key list is empty."
                    )

            # 清理所有保存的状态
            _preserved_vertex_old_api_keys_for_reset = None
            _preserved_vertex_next_key_in_cycle = None

        return _singleton_instance


async def reset_key_manager_instance():
    """
    重置 KeyManager 单例实例。
    将保存当前实例的状态（失败计数、冷却/禁用状态、旧 API keys、下一个 key 提示）
    以供下一次 get_key_manager_instance 调用时恢复。
    """
    global _singleton_instance, _preserved_failure_counts, _preserved_vertex_failure_counts, _preserved_key_cooldowns, _preserved_vertex_key_cooldowns, _preserved_disabled_keys, _preserved_disabled_vertex_keys, _preserved_old_api_keys_for_reset, _preserved_vertex_old_api_keys_for_reset, _preserved_next_key_in_cycle, _preserved_vertex_next_key_in_cycle
    async with _singleton_lock:
        if _singleton_instance:
            # 1. 保存失败计数、冷却和禁用状态
            async with _singleton_instance.failure_count_lock:
                _preserved_failure_counts = (
                    _singleton_instance.key_failure_counts.copy()
                )
                _preserved_key_cooldowns = (
                    _singleton_instance.key_cooldowns.copy()
                )
                _preserved_disabled_keys = set(
                    _singleton_instance.disabled_keys
                )
            async with _singleton_instance.vertex_failure_count_lock:
                _preserved_vertex_failure_counts = (
                    _singleton_instance.vertex_key_failure_counts.copy()
                )
                _preserved_vertex_key_cooldowns = (
                    _singleton_instance.vertex_key_cooldowns.copy()
                )
                _preserved_disabled_vertex_keys = set(
                    _singleton_instance.disabled_vertex_keys
                )

            # 2. 保存旧的 API keys 列表
            _preserved_old_api_keys_for_reset = _singleton_instance.api_keys.copy()
            _preserved_vertex_old_api_keys_for_reset = (
                _singleton_instance.vertex_api_keys.copy()
            )

            # 3. 保存当前粘性 Key。不要通过 get_next_key() 探测循环位置，
            # 否则重置配置时会实际推进旧实例的轮询状态。
            _preserved_next_key_in_cycle = (
                _singleton_instance.current_sticky_key
                if _singleton_instance.api_keys
                else None
            )
            _preserved_vertex_next_key_in_cycle = (
                _singleton_instance.current_sticky_vertex_key
                if _singleton_instance.vertex_api_keys
                else None
            )

            _singleton_instance = None
            logger.info(
                "KeyManager instance has been reset. State (failure counts, "
                "cooldowns, disabled keys, old keys, next key hint) preserved "
                "for next instantiation."
            )
        else:
            logger.info(
                "KeyManager instance was not set (or already reset), no reset action performed."
            )

"""
数据库连接池模块
"""
from databases import Database
from sqlalchemy import create_engine, MetaData
from sqlalchemy.orm import declarative_base

from app.config.config import settings
from app.database.urls import build_database_urls
from app.log.logger import get_database_logger

logger = get_database_logger()

# 数据库URL
DATABASE_URL, ASYNC_DATABASE_URL = build_database_urls(settings)

# 创建数据库引擎
# pool_pre_ping=True: 在从连接池获取连接前执行简单的 "ping" 测试，确保连接有效
engine = create_engine(DATABASE_URL, pool_pre_ping=True)

# 创建元数据对象
metadata = MetaData()

# 创建基类
Base = declarative_base(metadata=metadata)

def build_async_pool_options(database_type: str) -> dict[str, int]:
    """Return connection pool options supported by each async database driver."""
    database_type = database_type.strip().lower()
    if database_type == "sqlite":
        return {}

    options = {"min_size": 5, "max_size": 20}
    if database_type == "postgresql":
        options["max_inactive_connection_lifetime"] = 1800
    elif database_type == "mysql":
        options["pool_recycle"] = 1800
    return options


database = Database(
    ASYNC_DATABASE_URL,
    **build_async_pool_options(settings.DATABASE_TYPE),
)

async def connect_to_db():
    """
    连接到数据库
    """
    try:
        await database.connect()
        logger.info(f"Connected to {settings.DATABASE_TYPE}")
    except Exception as e:
        logger.error(f"Failed to connect to database: {str(e)}")
        raise


async def disconnect_from_db():
    """
    断开数据库连接
    """
    try:
        await database.disconnect()
        logger.info(f"Disconnected from {settings.DATABASE_TYPE}")
    except Exception as e:
        logger.error(f"Failed to disconnect from database: {str(e)}")

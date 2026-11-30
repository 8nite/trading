import os
from pymongo import MongoClient
from pymongo.database import Database
from dotenv import load_dotenv

load_dotenv()

_client: MongoClient | None = None

def get_db() -> Database:
    global _client
    if _client is None:
        uri = os.getenv("MONGO_URI")
        _client = MongoClient(
            uri,
            serverSelectionTimeoutMS=10000,
            socketTimeoutMS=30000,
            connectTimeoutMS=10000,
            retryWrites=True,
            retryReads=True,
        )
    db_name = os.getenv("MONGO_DB", "algo_trading")
    return _client[db_name]

def get_collection(name: str):
    return get_db()[name]

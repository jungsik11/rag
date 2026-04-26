import os
from pymongo import MongoClient
from dotenv import load_dotenv

print("--- Start Mongo Ping Test ---")
load_dotenv()
uri = os.getenv("MONGO_URI")
print(f"URI found: {bool(uri)}")
if uri:
   print(f"Connecting to: {uri.split('@')[-1]}")
   try:
       client = MongoClient(uri, serverSelectionTimeoutMS=5000)
       client.admin.command('ping')
       print("✅ PING SUCCESS!")
   except Exception as e:
       print(f"❌ PING FAILED: {e}")
print("--- End Mongo Ping Test ---")

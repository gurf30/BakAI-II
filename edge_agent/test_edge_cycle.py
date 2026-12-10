import sys, os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from fastapi.testclient import TestClient
from backend.main import app
import edge_agent.bakai_edge_agent as agent

client = TestClient(app)

class LocalTestHttpx:
    @staticmethod
    def post(url, data=None, files=None, timeout=30.0):
        path = url.replace("http://127.0.0.1:8000", "")
        return client.post(path, data=data, files=files)

agent.httpx = LocalTestHttpx
agent.run_cycle()

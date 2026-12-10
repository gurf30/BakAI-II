import sys, os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from backend.ai_agent import ask_bakai

q = "Give me a short summary of the herd status today, and which 3 cows require urgent inspection due to a milk yield drop? Answer in Hebrew."
print("Question:", q)
print("\n--- BakAI Answer ---")
try:
    print(ask_bakai(q))
except Exception as e:
    print("API_ERROR:", repr(e))

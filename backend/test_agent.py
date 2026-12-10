import sys, os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from backend.ai_agent import ask_bakai

q = "תן לי סיכום קצר של מצב העדר היום, ואילו 3 פרות דורשות בדיקה דחופה בגלל ירידה בחלב?"
print("Question:", q)
print("\n--- BakAI Answer ---")
print(ask_bakai(q))

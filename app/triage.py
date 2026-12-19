"""Local, reproducible ML classification and advisory priority rules.

The included examples are synthetic training data, not production incident labels.
No text is sent to a third-party service.
"""

import json
import re
from functools import lru_cache
from pathlib import Path

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression

MODEL_VERSION = "tfidf-logreg-seed-v1"
TRAINING_FILE = Path(__file__).resolve().parent / "data" / "triage_examples.json"
MIN_SCORE = 0.34
MIN_MARGIN = 0.08


@lru_cache(maxsize=1)
def trained_model():
    dataset = json.loads(TRAINING_FILE.read_text(encoding="utf-8"))
    texts = [example for category in dataset for example in dataset[category]]
    labels = [category for category in dataset for _ in dataset[category]]
    vectorizer = TfidfVectorizer(ngram_range=(1, 2), strip_accents="unicode", stop_words="english", sublinear_tf=True)
    matrix = vectorizer.fit_transform(texts)
    model = LogisticRegression(max_iter=1000, C=8, random_state=42)
    model.fit(matrix, labels)
    return vectorizer, model


CRITICAL_SIGNALS = (
    "ransomware", "data breach", "active compromise", "all employees", "entire office",
    "company wide", "production down", "all users", "widespread outage",
)
HIGH_SIGNALS = (
    "cannot work", "unable to work", "work stopped", "blocked", "cannot log in",
    "unable to log in", "cannot access", "no access", "will not power on",
    "won t start", "phishing", "malware", "compromised account", "stolen laptop",
)
LOW_SIGNALS = ("how to", "information", "cosmetic", "routine request", "training", "request installation")


def priority_suggestion(text):
    normalized = re.sub(r"[^\w]+", " ", text.casefold()).strip()
    for priority, signals in (("Critical", CRITICAL_SIGNALS), ("High", HIGH_SIGNALS), ("Low", LOW_SIGNALS)):
        for signal in signals:
            if re.search(r"(?<!\w)" + re.escape(signal) + r"(?!\w)", normalized):
                return priority, f"Suggested from impact wording: '{signal}'. Confirm the real business impact."
    return "Medium", "No explicit critical, blocking or routine-request signal; confirm impact manually."


def classify(title, description):
    text = title + " " + description
    vectorizer, model = trained_model()
    vector = vectorizer.transform([text])
    probabilities = model.predict_proba(vector)[0]
    ranked = sorted(zip(model.classes_, probabilities), key=lambda item: float(item[1]), reverse=True)
    best_category, best_score = ranked[0]
    second_score = ranked[1][1]
    if vector.nnz == 0 or best_score < MIN_SCORE or best_score-second_score < MIN_MARGIN:
        category = "Other"
        category_reason = "Weak or ambiguous model signal; manual classification recommended."
    else:
        category = str(best_category)
        category_reason = "Category predicted from local text features; verify before routing."
    priority, priority_reason = priority_suggestion(text)
    return {
        "predicted_category": category,
        "model_score": round(float(best_score), 4) if vector.nnz else 0.0,
        "suggested_priority": priority,
        "category_reason": category_reason,
        "priority_reason": priority_reason,
        "triage_model": MODEL_VERSION,
    }


PREDICTION_FIELDS = ("predicted_category", "model_score", "suggested_priority",
                     "category_reason", "priority_reason", "triage_model")


def prediction_for(ticket):
    if all(ticket.get(field) is not None for field in PREDICTION_FIELDS):
        return {field: ticket[field] for field in PREDICTION_FIELDS}
    # Legacy tickets are classified on demand; GET does not modify the record.
    return classify(ticket["title"], ticket["description"])


class EngineerNotFound(Exception):
    pass


class SkillRepository:
    """Match explicitly configured engineer skills, then rank by active load."""
    def __init__(self, database):
        self.database = database

    def list(self):
        with self.database.connection() as db:
            engineers = db.execute("""SELECT u.id,u.name,
                (SELECT COUNT(*) FROM tickets t WHERE t.assignee_id=u.id
                 AND t.archived=0 AND t.status IN ('Assigned','In Progress')) AS active_tickets
                FROM users u WHERE u.role='engineer' ORDER BY u.name,u.id""").fetchall()
            skills = db.execute("SELECT engineer_id,category FROM engineer_skills ORDER BY category").fetchall()
            grouped = {}
            for skill in skills:
                grouped.setdefault(skill["engineer_id"], []).append(skill["category"])
            return [{**dict(row), "skills": grouped.get(row["id"], [])} for row in engineers]

    def replace(self, engineer_id, skills):
        with self.database.connection() as db:
            engineer = db.execute("UPDATE users SET role=role WHERE id=? AND role='engineer' RETURNING id", (engineer_id,)).fetchone()
            if not engineer:
                raise EngineerNotFound("Engineer not found.")
            db.execute("DELETE FROM engineer_skills WHERE engineer_id=?", (engineer_id,))
            for category in sorted(set(skills)):
                db.execute("INSERT INTO engineer_skills(engineer_id,category) VALUES (?,?)", (engineer_id, category))
        return next(row for row in self.list() if row["id"] == engineer_id)

    def recommend(self, category, limit=5):
        with self.database.connection() as db:
            rows = db.execute("""SELECT u.id,u.name,COUNT(t.id) AS active_tickets
                FROM users u JOIN engineer_skills s ON s.engineer_id=u.id
                LEFT JOIN tickets t ON t.assignee_id=u.id AND t.archived=0
                    AND t.status IN ('Assigned','In Progress')
                WHERE u.role='engineer' AND s.category=?
                GROUP BY u.id,u.name ORDER BY COUNT(t.id),u.id LIMIT ?""", (category, limit)).fetchall()
            return [{**dict(row), "matched_skill": category} for row in rows]

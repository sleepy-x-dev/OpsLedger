import os
import re
from rank_bm25 import BM25Okapi

STOP_WORDS = {
    "a", "an", "the", "is", "are", "was", "were", "do", "does", "did",
    "can", "could", "would", "should", "what", "when", "where", "who",
    "why", "how", "i", "my", "you", "your", "me", "to", "for", "of",
    "in", "on", "at", "by", "with", "about", "there", "it", "this", "that",
}


def tokenize(text: str) -> list[str]:
    """Lowercase word tokenizer with basic stop-word removal."""
    words = re.findall(r"[a-z0-9]+", text.lower())
    return [w for w in words if w not in STOP_WORDS]

def load_kb_chunks(kb_dir: str = "kb") -> list[dict]:
    """Reads all .md files in kb/ and splits them by '## Section'."""
    chunks = []
    for filename in sorted(os.listdir(kb_dir)):
        if not filename.endswith(".md"):
            continue

        path = os.path.join(kb_dir, filename)
        with open(path, "r", encoding="utf-8") as f:
            content = f.read()

        # Pull simple metadata from the top of the file
        eff_match = re.search(r"Effective:\s*(\d{4}-\d{2}-\d{2})", content)
        effective_date = eff_match.group(1) if eff_match else "2000-01-01"
        is_addendum = "Supersedes:" in content

        # Split into sections starting with ##
        parts = re.split(r"(?=^## )", content, flags=re.MULTILINE)
        for part in parts:
            part = part.strip()
            if not part.startswith("## "):
                continue
            lines = part.splitlines()
            section_title = lines[0].replace("## ", "").strip()
            body = "\n".join(lines[1:]).strip()

            chunks.append({
                "doc_id": filename,
                "section": section_title,
                "effective_date": effective_date,
                "is_addendum": is_addendum,
                "text": body,
                "citation": f"[{filename}, {section_title}]",
            })
    return chunks


class PolicyRetriever:
    def __init__(self, kb_dir: str = "kb", min_score: float = 2.0):
        self.chunks = load_kb_chunks(kb_dir)
        self.min_score = min_score
        corpus = [tokenize(c["section"] + " " + c["text"]) for c in self.chunks]
        self.bm25 = BM25Okapi(corpus)

    def search(self, query: str, top_k: int = 3) -> dict:
        """Returns matching policy chunks, putting newer addendums first."""
        scores = self.bm25.get_scores(tokenize(query))

        ranked = []
        for idx, score in enumerate(scores):
            if score > 0:
                chunk = dict(self.chunks[idx])
                chunk["score"] = round(float(score), 3)
                ranked.append(chunk)

        # Sort by BM25 score first
        ranked.sort(key=lambda x: x["score"], reverse=True)
        top = ranked[:top_k]

        # If nothing scored high enough, abstain honestly
        if not top or top[0]["score"] < self.min_score:
            return {"found": False, "chunks": [], "message": "I don't know based on our policy documents. Escalating to a human agent."}

        # Our fix: if an addendum is in the top results, push it to the very front
        top.sort(key=lambda x: (x["is_addendum"], x["effective_date"], x["score"]), reverse=True)

        return {"found": True, "chunks": top, "message": "OK"}
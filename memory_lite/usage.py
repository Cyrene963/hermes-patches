"""Counters share a database with notes but never store prompts or identities."""

from .policy import ASTRA, SOL


class Usage:
    def meter(self, kind, model, usage):
        # Keep fixed dimensions only. Never persist prompts, session IDs or arbitrary labels.
        model = model if model in (SOL, ASTRA) else "other"
        u = usage if isinstance(usage, dict) else {}

        def count(k):
            n = u.get(k)
            return n if type(n) is int and 0 <= n < 10**12 else 0

        cached = count("cache_read_tokens")
        inp = (
            count("prompt_tokens")
            if "prompt_tokens" in u
            else count("input_tokens") + cached + count("cache_write_tokens")
        )
        known = any(
            k in u
            for k in (
                "prompt_tokens",
                "input_tokens",
                "output_tokens",
                "completion_tokens",
            )
        )
        with self.connect() as db:
            db.execute(
                """INSERT INTO usage VALUES(date('now'),?,?,1,?,?,?,?)
                ON CONFLICT(day,kind,model) DO UPDATE SET calls=calls+1,missing=missing+excluded.missing,
                input=input+excluded.input,cached=cached+excluded.cached,output=output+excluded.output""",
                (
                    kind,
                    model,
                    int(not known),
                    inp,
                    cached,
                    count("output_tokens") or count("completion_tokens"),
                ),
            )

    def report(self):
        with self.connect() as db:
            return [
                dict(r)
                for r in db.execute("SELECT * FROM usage ORDER BY day DESC,kind,model")
            ]

"""Voice Task Factory: the benchmark questions, spoken.

Each pidfactory task becomes spoken items in five language variants (en, ta, hi, Tanglish,
Hinglish), synthesised with Gemini-TTS in several voices and styles, mixed with plant noise
at five levels, with disfluencies (false starts, mid-question corrections, fillers). The
runner plays them into Saathi's live gateway and the scorer writes accuracy with 95%
intervals per family|level|language|noise into the trust table and BigQuery.

Everything synthetic is labelled synthetic. Real recordings (recordings/manifest.csv)
are scored and reported separately, never pooled with TTS items."""

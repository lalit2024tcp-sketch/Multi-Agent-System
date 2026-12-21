# Evaluation and output limitations

- Lexical groundedness checks are not reliable semantic evaluation: word overlap cannot establish that a claim follows from evidence. Runtime output handling does not use lexical matching as a groundedness evaluator. Groundedness scoring is performed only by the separate LLM-as-a-judge evaluation path.
- The runtime sensitive-information filter currently redacts email-shaped strings and long digit sequences. It can miss names, addresses, identifiers in other formats, and contextual sensitive information, and may redact benign numbers.
- LLM judge scores may vary by model and run. Failed or unavailable judging is reported without a score; no score should be inferred for those cases.

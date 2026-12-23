# Private Vault Directory

This folder is **hard-excluded** by `local-md-rag` at walk, read, index, search, embedding, and audit time.

Any directory name listed in `MD_RAG_PRIVATE_DIRS` (defaults always include `private-vault`, `.private`, `.local-md-rag`, `.obsidian`, `.trash`, `.git`, `node_modules`, `__pycache__`) is blocked on both lexical paths and symlink-resolved targets.

Even if you place a symlink inside `knowledge/` pointing to a file in `private-vault/`, `local-md-rag` resolves the symlink first and refuses to index or return it.

Example secret note marker (never indexed): `XZQ9PRIVATECANARY7781`

# kuterlapa-embed

The embedding provider for Kuterlapa. It turns text into vectors, so the
models can search notes and conversations by meaning (`memory_search`).

Backends, set in `~/.config/kuterlapa/embed.toml`:

- `mlx`: a local Qwen3-Embedding model on Apple Silicon (install with the
  `mlx` extra).
- `openai`: any server with the OpenAI embeddings API, such as a hosted
  provider, Ollama or llama.cpp.
- `remote`: another machine's backend over SSH, for a computer that should
  not embed itself. It starts `ssh <host> kuterlapa-embed serve-backend`
  when it first needs it; that machine needs kuterlapa-embed in
  `~/.local/bin` and its own embed.toml. A dropped connection is made
  again on the next request.

See `config/embed.toml.example` in the repository.

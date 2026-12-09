# Local process supervision

The backend's `ProcessSupervisor` owns local inference child processes. It
launches argument arrays without a shell, accepts only loopback health URLs,
waits for an explicit ready response, captures bounded stderr diagnostics,
and shuts down children in reverse launch order.

## llama.cpp integration

`LlamaCppRuntime` supplies two server specifications to the generic
supervisor:

- **Generation:** the answer GGUF, OpenAI-compatible chat API, and a
  conservative 4096-token context.
- **Embeddings:** the embedding GGUF with llama.cpp's `--embedding` mode.

Both servers bind explicitly to `127.0.0.1`, use independently allocated
ports, disable the built-in web UI, and must pass `GET /health` before startup
is reported successful. A failed second process causes the supervisor to
stop the first process as part of group rollback.

The runtime resolves the executable from the application resource layout and
model paths from the installed model manifest plus the per-user data directory.
The renderer cannot provide executable paths, model paths, or network
endpoints.

## Runtime prerequisites

The repository does not yet contain the llama.cpp executable or downloaded
model artifacts. Until setup installs those verified files, an
`engine_start` request returns a clear missing-artifact error. This is
intentional: the app must not silently download models or report a server as
ready when it is not.

The runtime uses the documented llama.cpp `/health` response: HTTP 200 with
JSON `{"status":"ok"}`. A 503 response while a model is loading is not ready.

# Models and voice

Sibillo answers with the models you connect: local servers on your network, remote providers, or both.

## Connect a model

Sign in to the web app as the administrator, open **Settings**, then
**Models**, and choose **Add a connection** (MOD-008). Then choose the
provider (MOD-022, UX-051):

- **Remote providers**: OpenRouter, OpenAI, Anthropic, Google Gemini,
  Mistral, DeepSeek, xAI, Groq, Cerebras, Together AI, Fireworks AI,
  Moonshot AI, Z.ai and Alibaba Cloud. Each needs only its API key; the
  dialog links to the page where you create it. Sibillo speaks to each in
  its own API, and knows each model's context window and price from the
  provider or from the price catalog it ships.
- **On your network**: Ollama, DwarfStar, LM Studio, llama.cpp and vLLM.
  Each needs the address of the computer it runs on, like
  `http://192.168.1.10:11434/v1`, and the dialog says how to start the server
  so that it listens on your network, with the options it needs.
  Addresses on your local network work only for the server's administrator,
  the account `setup` created (MOD-009). Use the computer's address on your
  network, not `127.0.0.1` or `localhost`: Sibillo runs in its own
  containers, where those addresses lead to Sibillo itself.
- **Other OpenAI-compatible server**: any other server with an
  OpenAI-compatible API, with its address and, if it needs one, its key.

The connection is tested step by step before it is saved, ending with a
short request to one of its models (MOD-025); if it fails, the test says
which step failed and why. Then choose the **Default model for everyone**
that new conversations start with. Anyone can switch models in a
conversation, from the message box. Each connection shows whether it works:
**Working**, **Failing since** a time, with the reason and how to fix it, or
**Not tested yet**; its runs keep it current, and **Test again** checks it
(MOD-024, UX-052). API keys are stored encrypted and never shown again, and
a key is sent only to the address it was given for: moving a server that
has a key to a new address asks for the key again, or for its removal
(ADR-0117).

The same can be done through the API. With Ollama on your network:

```bash
TOKEN=$(curl -s http://127.0.0.1:8080/v1/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username": "YOUR-USERNAME", "password": "YOUR-PASSWORD", "device_name": "terminal"}' \
  | python3 -c 'import json, sys; print(json.load(sys.stdin)["token"])')
CONNECTION=$(curl -s http://127.0.0.1:8080/v1/tenant/connections \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"name": "Home server", "kind": "ollama", "base_url": "http://192.168.1.10:11434/v1"}' \
  | python3 -c 'import json, sys; print(json.load(sys.stdin)["id"])')
curl -s -X PUT http://127.0.0.1:8080/v1/tenant/default-model \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d "{\"connection_id\": \"$CONNECTION\", \"model\": \"llama3.2\"}"
```

For a remote provider, send its kind and key instead, such as
`{"name": "Anthropic", "kind": "anthropic", "api_key": "sk-ant-..."}`.
OpenRouter reports the cost of each answer, which is recorded as it is, in
US dollars; the cost of other providers' answers comes from the price
catalog.

### The context window of your own models

Sibillo's instructions and tools take about 9,000 tokens before the
conversation starts, so a model of your own needs a context window well
above that: 32768 tokens, which a new connection starts with, is a good
choice, and 16384 about the least (ADR-0168). The server must run the model
with that window too:

- **Ollama** often starts with 4096 tokens, and cuts what does not fit. Start
  it with `OLLAMA_CONTEXT_LENGTH=32768`. Sibillo asks Ollama for its real
  window when you connect it and after every answer, and the connection's
  settings warn you when it is smaller than the connection's.
- **LM Studio, llama.cpp, vLLM, DwarfStar** and others: set the context
  length when you load the model, or with the server's own option.

A larger window needs more memory. If the computer cannot hold it, choose a
smaller model rather than a smaller window.

## Turn on voice

Voice turns need a model that transcribes and a model that reads aloud
(UX-005, ADR-0088). They come from your connections, like chat models: in
**Settings**, then **Models**, choose the **Transcription model**
and **Speech model**, with its voice. Then the message box offers **Dictate**
and **Hands-free**, and every answer **Read aloud**. The assistant is told
when a message was dictated, so it reads past misheard words, and in
hands-free mode that its answer will be read aloud, so it writes it for
listening.

- **OpenRouter** lists its transcription and speech models and their voices.
  Your voice then leaves your network, as the settings and the hands-free
  screen say.
- **Your own speech server** keeps it on your network: any server with
  OpenAI-compatible `/audio/transcriptions` and `/audio/speech`, such as
  [speaches](https://github.com/speaches-ai/speaches) (Whisper with Piper or
  Kokoro voices) or [LocalAI](https://github.com/mudler/LocalAI). Add it as a
  connection; its models whose names say `whisper`, `transcribe` or `stt`
  transcribe, those that say `tts`, `speech`, `voice`, `kokoro` or `piper`
  speak, and you type the voice's name. Small CPUs transcribe well with
  Whisper `small`; the local voices sound plainer than remote ones.

Hands-free mode is made for the car: one large button, and your headset's or
car's next-track button, start and end a turn, and short sounds tell you
when it listens, works and answers. Once an answer is read, it listens
again by itself, so a conversation needs one press per turn, to end it. Keep the phone unlocked with the app
open: a web app stops recording when the screen locks.

# Changelog

All notable changes to this project are documented here.

## [Unreleased]

- **Changed:** a plain-http `ARMOR_VOICE_SERVER_URL` to another machine is now refused at start-up, so the operator token does not cross the network in clear; `ARMOR_VOICE_ALLOW_PLAIN_SERVER=1` accepts it as before. This machine (127.0.0.1, ::1, localhost, or its own address in the house) and https are not affected.
- The README says that silence and the lights ask for a spoken yes, and why a panel may ask for a PIN to disarm.

### Changed

- The test counts and figures of the README match what runs now.
- `GET /healthz` also says `ready`, `can_hear`, `can_speak` and `wake`.
- The number of the screen is understood said as a number ("forty two", "cuarenta y dos", "四十二"), in the eight languages; what is not two digits is not counted as a wrong try.
- More everyday ways of arming, disarming and silencing in Spanish, German, French and Italian ("unscharf schalten", "désarme l'alarme", "disinserisci l'allarme").

### Added

- `GET /v1/metrics` (with the token): turns, understood, not understood, failed and the time answering. Numbers only.
- The `armor-voice-service` command.

### Fixed

- **An order could be carried out after the panel had given up:** the whole turn has one deadline; past it no order is sent, and an order with no answer in time is answered as of unknown result.
- **With the closed grammar the panic phrase was never heard:** the turn is heard a second time without the list, only for the panic check (`ARMOR_VOICE_PANIC_FREE=off` turns it off).
- **A question about the lights survived a "no" to something else:** each panel has one question at a time, and a new order drops it.
- Two panels no longer share the state of the wake word detector.
- A refused request with a body no longer spoils the next request on the same connection.
- A spoken PIN is no longer shown to the panic check; an answer from the server that is not a JSON object is told as no answer; a reply too long to play says `audio_omitted`.

## [0.4.4] - Stricter spoken confirmation and line-break checks

### Fixed

- **Noise or a filler word no longer confirms an order:** in Spanish an empty entry in the list of yeses let a single dot or "oye" confirm disarming.
- **A sentence that only begins with a yes confirms nothing:** the confirmation is a yes, alone or with polite words; anything else asks nothing of the server.
- **Screenshots in the README:** pictures of this repository running on made-up sample data, with a caption in each of the eight languages.
- **What has been proven on real hardware:** the manifest says bench evidence; the spoken orders of the solar touch screen have worked on the bench.
- The test count in the READMEs matches the tests that run now.
- **A panel id, a wake model file name or a release version that ended in a line break was taken as good, and a version could be written with the digits of other scripts:** the id of a wall panel (`X-Armor-Panel`), the file name of a model and the version of a release of the models must now match their form to the last character, and a version takes only the digits 0 to 9.

## [0.4.3] - Resident speech programs, spoken orders from a closed list and author headers

### Changed

- **The workflow that fetches the other repositories tries a failed clone again:** up to three attempts with a short wait, so a network hiccup no longer turns the run red.
- The README files in the eight languages state the current number of automated tests, 338.
- Tests for branches that no test reached: the grammar tool writing one language, two equally close queries in the suggestion, an offer that expired while another client spoke, a silence asked with no server, signing a release without a signer, and a transcription with a length that is not a number or with the service busy.
- The name and e-mail of the author are now in the file headers and at the start of the README.
- Tests for the exact form of the names that come from outside: the id of a wall panel (up to 64 characters, no leading sign, ASCII only), the file name of a wake model (2 to 61 characters before `.onnx`) and the version of a release of the models (three or four numbers), with their limits to the character.

- **The service can write down an order out of a closed list:** `POST /v1/transcribe` takes a recording and the list of phrases the caller understands (header `X-Armor-Grammar`, base64 of a JSON array, at most 256 phrases) and answers `{"heard": "..."}` with what the speech engine wrote, using that list as its grammar. It understands nothing, asks nothing of the server, carries out nothing and keeps nothing; a request without a list is refused. ARMOR-SERVER uses it for the solar wall screen. Not tried with a real model.

- **The speech programs can stay running instead of starting at every turn, off by default:** with `ARMOR_VOICE_RESIDENT=on` each program is started once with `--serve`, loads its model once and answers turn after turn, one program for each language in use (at most two for hearing and two for speaking); one that stops answering is stopped and started again, and one still loading is left to finish. `ARMOR_VOICE_RESIDENT_PRELOAD` loads the languages of a list when the service starts. The programs of ARMOR-DEVOPS have that form. Tested with stand-in programs only; not tried with the real models or on the CM5. See [docs/SERVICE.md](docs/SERVICE.md).

- The generated README files (eight languages) are regenerated from the current sources, so the figures they state (test counts and the like) match the repository again.
- **Silencing the alarm by voice with the silence policy off now asks for a spoken yes too:** the panel reads back the words it heard and names the action ("Silence the alarm? Say yes to confirm.", in the eight languages), and only a yes from the same panel, within half a minute and once, sends the silence on to the server (which is not asked a second time). It is the same mechanism as the lights; `ARMOR_VOICE_CONFIRM_ACTIONS=off` does not affect it. The PIN, the number on the screen and the double turn policies are unchanged. Host tests only.

## [0.4.2] - Read back what was heard, a closed grammar for the recogniser and a corpus measure

- **The words that were heard are read back before any order that does something:** the question before arming or disarming now starts with what the recogniser wrote ("I heard: ...", in the eight languages), so an order heard as its opposite ("desactiva la alarma" written as "activa la alarma") is told and can be refused with a no.
- **The lights ask for a spoken yes too:** `lights_on` and `lights_off` are no longer asked of the server on the first thing said; the panel reads back the words and names the action, and only a yes from the same panel, within half a minute and once, sends the order on. `ARMOR_VOICE_CONFIRM_ACTIONS=off` turns that off for the lights; arming and disarming are never affected.
- **A closed grammar for the recogniser (`ARMOR_VOICE_GRAMMAR=on`, off by default):** `grammar.py` writes, for each of the eight languages, the list of every phrase of the closed list plus the words of yes and no and the digit words, and `[unk]`; the speech program gets it in `ARMOR_VOICE_ENGINE_GRAMMAR` (the form Vosk takes for a restricted grammar). `python -m armor_voice_ai.grammar LANGUAGE` prints it. Host tests only: not tried with a real model or a microphone.
- **A prefix that a recogniser splits is joined:** "des activa la alarma", "des ativa o alarme", "dis attiva l'allarme" and "dis arm" are read as the disarm phrases; "activa la alarma" stays arming.
- **A corpus of written transcripts and a tool that measures the closed list on it (`tools/voice_corpus_eval.py`, `tests/voice_corpus.json`):** lines understood as expected, missed, wrong and swapped (arming for disarming), per language, reproducibly and with no audio; the tool fails on any wrong or swapped line and a test keeps the figures. The figures are about the lines of that file, which were written by hand: they say nothing about real recognition.

## [0.4.1] - Disarm by voice, spoken-turn wording and recogniser text handling

- **A speech program finds its home folder on Windows:** `USERPROFILE` is passed to the engines; without it Vosk did not start.
- **Disarming by voice from the wall panel, when the server allows it:** with `panel_disarm: voice` in the policy of the turn the panel asks "Disarm the system? Say yes to confirm." and disarms after a spoken yes; without it (or from an older server) disarming stays on the screen. The server sends it unless a PIN is asked to disarm.
- **The question before arming or disarming names the action,** in the eight languages, so that an order heard as its opposite can be refused.
- **What speech recognisers write is understood:** Japanese and Chinese with spaces between words, and German compound verbs written as two words. Tried with Vosk on speech synthesised by Piper on a computer (no microphone): many phrases are recognised, not all; with the small Portuguese model and a European Portuguese synthetic voice almost none were.
- **No workflow runs on a timer any more:** the scheduled triggers (and the notice sent to the central dashboard, where there was one) are removed, so GitHub Actions only works on the software of this repository when it changes or when a person starts it.

## [0.4.0] - More tests of the Wyoming service

- The CI fetches the sibling repositories from the server and the owner it runs on, so it also works on a copy of the ecosystem hosted somewhere else.
- **Tests for the Wyoming service with input that is wrong in every way:** data after the header that is not JSON, not an object or cut short, a payload cut short, lengths that are negative, huge or not whole numbers, headers that are not events or are too long, a refused listening address, peers that send rubbish beyond the number of slots, and the start-up of the program.

## [0.3.9] - Did-you-mean for nearly said questions (off by default) and UTF-8 output of the shared tools

- **An optional "did you mean" for a question that was nearly said, off by default:** with `ARMOR_VOICE_SUGGEST=on`, words that are not on the closed list but are very close to a phrase of a command that only asks are answered with "did you mean ...? say yes or no" (in the eight languages); a spoken yes asks that phrase, a no cancels, and the offer belongs to the panel that heard it and expires (`ARMOR_VOICE_SUGGEST_TTL_S`, 5 to 60 s, default 15). How close the words must be is `ARMOR_VOICE_SUGGEST_MIN` (0.80 to 0.99, default 0.85; a wrong value falls back to the default, never to a looser rule). A command that does something (arm, disarm, silence, the lights) is never offered, a phrase already on the list is never offered, and two phrases of different commands that are equally close offer nothing. Tests of the rule, the settings, every language and the turn.
- **The shared tools read the output of processes as UTF-8:** `tools/status_lights.py`, `tools/sync_manifests.py` and `tools/universal_readme_check.py` are the current copies; on Windows a character outside the code page no longer breaks a check.

## [0.3.8] - Cut or garbled answers and differently encoded files handled

- **A cut or garbled server answer is "server not answering" instead of an unhandled error**, and the check for a panic phrase never raises because of it.
- **Token and word files saved with a byte-order mark are read**, and a token file in another encoding ends with a message that says so.
- **The shared project tool is the current one:** the copy follows the shared repository, which now knows the new solar panel node.
- **The shared CI workflow pins the current setup-java action:** the line follows the template of the shared repository.
- **The copy of the shared validator is current:** `tools/armor_ci_validate.py` now also checks with `node --check` that the scripts served to a browser parse, in a repository that has them under `panel/` or `public/`.

## [0.3.7] - Silencing by voice from the panel, a checked server address, simulator evidence and generated file trees

- **The structure generator can write a figure read from the code:** `tools/make_structure.py` resolves `{{fact:NAME|LAST}}` in the descriptions of `docs/structure.json` where the documentation tools are next to the repository, and writes LAST (the figure it had when last written) everywhere else, so a repository still builds on its own.
- **The Security and Updates lights of the Project status table follow the evidence ceiling:** they cannot be above what the Hardware row may show for the evidence of the manifest, and Security is never green; the rows that were higher are now orange in the eight READMEs, and `tools/status_lights.py` is the new shared copy.
- **The file tree of the README is drawn from the structure source:** the text tree in the eight READMEs is generated from `docs/structure.json`, the file that also draws the picture, so the two cannot disagree.
- **Sixteen commands, not fifteen:** the READMEs and the docs count the `last_camera` question (eleven commands that ask, five that act, 450 phrases), and the text tree of the eight READMEs lists the wake word detector, the Wyoming handler and the wake word model tools.
- **The architecture and repository structure pictures cover the wake word detector, the Wyoming handler and the wake word model tools:** both pictures are now drawn from `docs/architecture.json` and `docs/structure.json`, which the repository checks against its files; the structure picture lists every module of the service, in the eight languages.
- **The shared tools of the manifest and the status lights gain an opt-in strict check of the evidence:** `sync_manifests.py` and `status_lights.py` take `--strict-evidence` (off by default; `ARMOR_STRICT_EVIDENCE=1` switches it on for `armor_ci_validate.py`).
- When a silence is confirmed on the panel and the server asks for one more confirmation, the order kept for it is the one first said, no longer the words of the proof (the yes, or nothing for a PIN or a number); the whole way of a silence is played against the shared vector for every mode.
- **A silence by PIN said on the panel is now carried out:** with the server policy `pin` the service asked the server side for a PIN that the panel had already checked and never sends, so the command stayed waiting. The turn now hands on a single use confirmation of the service, bound to the panel (or to the operator when none is behind the turn), after the person has proved the PIN here; the PIN itself is still never kept or sent. `off`, `double_turn` and `challenge` are unchanged.
- **A disarm said at the panel is refused before the server is asked:** the matrix of risks is read as soon as the words are understood, so the server receives no call at all for an intent that only the screen may carry out (the check on its answer stays as a second barrier). The panic phrase is still looked for first and the answer to the person is the same. Tests in the eight languages with every phrase of the disarm list.
- **Silencing the alarm by voice from the panel completes when the server also asks for its own confirmation:** once the person has said yes, said the PIN or the number on the screen, the token the server answered with is echoed back at once instead of leaving the silence waiting for a second yes nobody was asked for. Only a silence is completed this way; arming keeps its two turns, and a wrong PIN asks nothing of the server.
- **The address of the server is checked and a redirect is not followed:** the operator token goes only to `ARMOR_VOICE_SERVER_URL`; a redirect from it is refused, and an address that is neither `https` nor plain http to this machine logs a warning (`ARMOR_VOICE_ALLOW_PLAIN_SERVER=0` refuses it, the default `1` keeps the previous behaviour). The service and the Wyoming handler share the same check. Tests for the rule, the switch and the redirect.
- **The manifest says the evidence is a simulator, and the Integration light of the status table is orange:** the intent rules and the service have run on the test bench, but no microphone or speech engine has, so the project no longer claims bench evidence.

## [0.3.6] - Wyoming handler for Home Assistant, last camera question, generic wake word and wider tests

- **A Wyoming handler for Home Assistant's Assist, off by default:** `python -m armor_voice_ai.wyoming` (it starts only with `ARMOR_VOICE_WYOMING=on`) answers the `describe` and `transcript` events of the Wyoming protocol over the same closed list of commands: a question of the list (`QUERIES`) is asked to the server and its speech comes back as `handled`; a command that does something is never carried out from there (the answer says to use the app or the panel), and words that are not on the list are `not-handled`. It listens on the loopback address only unless `--allow-remote` (the protocol has no token), takes no audio, limits the size and number of events and connections, and never logs what was said. The fixed texts are in the eight languages. Tried on a computer with a stand-in server and a real local connection; not tried against a Home Assistant.
- **A new spoken question, which camera saw movement last:** the closed list of commands has `last_camera` (a query, nothing changes, the wall panel may carry it) with its phrases in the eight languages; the server answers it from its latest camera alarm. Tests of the phrases in every language and of the risk matrix include it.
- **The wake word starts with the generic model of openWakeWord:** with `ARMOR_WAKE_WORD=on` and no `wake_words.json`, the service uses the stock model `hey_jarvis_v0.1.onnx` (threshold 0.5) for the eight languages, from the folder `ARMOR_WAKE_MODELS` names; `ARMOR_WAKE_GENERIC=off` uses the family's own two words (hey armor, oye armor) instead, and a `wake_words.json` always wins. The check and the release tools still look at the family's own models. Training the family's own models stays as a later improvement published in the releases. Tests of the defaults and of the switch.
- **Two edges of the turn are tried:** a speech engine that gives no wave or exits with an error still lets the written answer go (without audio), and the questions that wait for a spoken yes are forgotten when their time is over, also those of other clients.
- **Tests of the two ways out of the release tool of the wake word models that nobody took:** a release without `--sign` writes the models and the manifest and no signature (a signer that is given but not asked for is not run), and a words file that cannot be read is a message and not a trace, with nothing written.
- **Tests of the branches nobody tried:** the PIN guard and the guard of the spoken number while they are locked (the third wrong try locks, even the right one is refused until the lock ends, a right one clears the count, digits that are not ASCII are wrong), the sentences a panel asks the service to say (no engine, empty or too long, an engine that makes nothing, too much or a torn sample, or fails to run), the audio left out of a reply that is too long, a question that goes stale while another panel speaks, and every wrong field of a request to the gateway.
- **The silence policy says when a phone is a screen:** `docs/SILENCE_POLICY.md` explains that the number of the challenge mode reaches a phone only when its person turned on the spoken turn of the Android or iPhone app (off by default), and that otherwise the phone is still the text route that asks for the signed confirmation.
- **A routine to train, check and release the wake word models:** `docs/WAKE_TRAINING.md` gives the training steps for the eight languages, the file the service expects (name from `wake_words.json`, 8 KiB to 8 MiB, ONNX with an input of `[batch, 16, 96]` and an output of `[batch, 1]`, weights inside the file) and the release routine. `python -m armor_voice_ai.wake_model_check` verifies a model or a whole folder against `wake_words.json` reading the file with the standard library only, and `python -m armor_voice_ai.wake_release` checks the models, writes a manifest of their hashes and has it signed by the signer of the releases (it never reads a key), so the models can be added to the release as signed assets. 18 tests build models in memory, including a wrong name, a wrong shape, a truncated file, an external weight and a signer that fails.

## [0.3.5] - The CI checks the coverage floor of this repository: a workflow of its own runs `tools/coverage_check.py` on every push and fails when the lines or the branches covered by the tests fall under the numbers of `docs/coverage_threshold.json` (

- **The CI checks the coverage floor of this repository:** a workflow of its own runs `tools/coverage_check.py` on every push and fails when the lines or the branches covered by the tests fall under the numbers of `docs/coverage_threshold.json` (the shared workflow checks a floor only where there is a `package.json`).

- **The service has a coverage floor, and its routes are tested to the edge:** `docs/coverage_threshold.json` holds the least the tests may cover (lines and branches) and `tools/coverage_check.py` runs the tests with coverage and fails under it. The new tests (`tests/test_service_routes.py`) reach the paths the happy path does not: a length header that is not a number, a body shorter than it promised, a service that is busy, the speech and wake routes with and without their parts, the check of the engines, a wrong PIN and a wake word that cannot start. The service module now has 99 % of its lines covered (it had 87 %).

- **An example `wake_words.json` for the eight languages:** `docs/wake_words.example.json` names a phrase, a model file and a threshold for English, Spanish, German, French, Italian, Japanese, Chinese and Portuguese (Portugal), and `docs/SERVICE.md` explains how to use it; a language whose model file is not there answers `wake_model_missing`, and the whole feature stays off unless `ARMOR_WAKE_WORD=on`. Two tests read the example through the same parser as the service, and four more run the openWakeWord detector with stand-in modules (library missing, model missing, a model loaded once, no score).

- **The README and the table of settings say how the wake word is switched on:** `POST /v1/wake` (its headers, its answer and the 403 it gives while it is off), `ARMOR_WAKE_WORD`, `ARMOR_WAKE_MODELS` and `ARMOR_WAKE_CONFIG` are in the eight languages, and the limits section no longer says there is no wake word.
- **A wake word that runs on this machine:** `POST /v1/wake` takes up to two seconds of 16 kHz mono 16-bit audio from a panel and answers whether the wake word ended in it (two 80 ms frames in a row over the threshold, then two seconds of quiet, per panel; no audio is kept). The detector is openWakeWord, loaded only when asked for (no account, no key, no cloud). It is OFF unless the service starts with `ARMOR_WAKE_WORD=on` (403 `wake_disabled` otherwise). The word is a setting: `wake_words.json` (`ARMOR_WAKE_CONFIG`) gives, for each of the eight languages, the phrase, the model file and the threshold (0.3 to 0.99); "hey armor" in English and "oye armor" in Spanish are the defaults, and a word for another language is added by training a model and writing one line. A line that is not valid is refused whole. 17 tests with a scripted detector.

- **Stand-in speech engines for the tests and the bench:** `tests/loopback_engine.py` is a speech-to-text and a text-to-speech command that recognise and say nothing a person could hear (every byte of the text is a block of samples, so a clip it makes reads back exactly and silence reads back as no words). A whole turn - the panel audio, the engine commands, the server voice route and the audio of the answer - now runs in the tests in all eight languages without a model, a microphone or a speaker. A green run proves the plumbing, not how well a real engine hears a voice.
- **The wall panel that spoke is handed back to the server:** `POST /v1/turn` reads the header `X-Armor-Panel` (the node id of the panel, as the server forwards it) and sends it on the `/api/v1/voice/command` and `/api/v1/voice/panic-check` calls, so that what a panel asked is written down as that panel. An id that is not a plain node id is dropped, and a turn without one carries none (the value lives only in that request). Two tests.

## [0.3.4] - The launchers find the shared repository through ARMORCOMMONDIR: build, build-test, test and run (.sh and .bat) use the folder named by that variable when it is set and the sibling ARMOR-COMMON folder otherwise, so a checkout... (and 3 more changes)

- **The launchers find the shared repository through `ARMOR_COMMON_DIR`:** `build`, `build-test`, `test` and `run` (`.sh` and `.bat`) use the folder named by that variable when it is set and the sibling `ARMOR-COMMON` folder otherwise, so a checkout with another layout builds without changing a file.
- **The transcript of a spoken turn is shown to the server before it is interpreted, so that the server can look for a panic phrase:** `ServerLink.panic_check` calls `POST /api/v1/voice/panic-check` with the operator token and the text just transcribed (three seconds at most); the answer is never read, so the service cannot tell a match from a miss, and a server that does not have the route, that refuses or that does not answer changes nothing in the turn. Whether anything is looked for is the server's setting `voice.panic_phrase` (off by default). Four tests.
- **One matrix of risk by intent:** `intent.RISK` says for every intent whether it asks or does, which confirmation it needs (none, the signed one, or the one the silence policy chooses), whether a PIN is the proof and whether the wall panel may carry it out; the sensitive set and the refusal of disarming from the panel read it instead of naming intents by hand.
- Tests: 134 (before 130): the matrix, punctuation of Japanese and Chinese transcripts, a spoken reply of 199,000 bytes (words only) and one of 190,000 (with audio), and an engine cut short by the turn budget.

## [0.3.3] - A silence mode with a number that is shown and not said, an audit that no longer keeps a reversible digest, a check of the speech engines before they are needed and the voiced marks of Japanese kept

- **The audit no longer keeps a digest that can be reversed:** the line of each decision carries `transcript_hmac`, an HMAC-SHA-256 of the words keyed by `ARMOR_VOICE_AUDIT_KEY` (or by a key of the run), instead of a plain SHA-256 that a dictionary of the known phrases would reverse; `ARMOR_VOICE_AUDIT_TRANSCRIPT` chooses `hmac` (the default), `sha256` (the old field) or `none`.
- **The voiced marks of Japanese are no longer dropped when the words are compared:** "ば" and "は" stay different words (only the accents of the other scripts are removed).
- **The speech engines can be tried before they are needed:** `--check-engines` runs each configured engine once on a sample and prints whether it works, how long it took and what it gave back.
- **A silence mode with a number that is shown, not said:** the policy `silence_confirmation: "challenge"` makes the first "silence" ask for a number of two digits that appears in the answer (`challenge`) for the screen of the panel and is not in the spoken reply; only that number, said within 20 seconds from the same panel, passes the command on. A loudspeaker or somebody outside the house cannot know it. Three wrong numbers in a row lock silencing by voice for five minutes for every panel, a number is good once, and a panel that cannot show it cannot silence by voice in this mode. The text route (`/v1/command`) has no screen and asks for the signed confirmation in this mode, never less. The new sentences are in the eight languages. Nothing changes unless the server sends the new value.
- Tests: 130 (before 118).

## [0.3.2] - The service can say a sentence out loud on request, the lights of Project status follow the evidence of the manifest and the pictures of the README from shared tools

- **The lights of Project status follow the evidence of the manifest:** the manifest says how far the repository has been shown to work (`evidence`: `host-test`, `simulator`, `bench` or `field`) and the validator fails when a light is above what that evidence and the maturity allow (`tools/status_lights.py`), so a green that never ran on real hardware cannot come back.
- **The service can say a sentence out loud on request:** `POST /v1/speak` takes `{text, language}` (300 characters at most, the same token) and answers the sentence made by the text-to-speech program as 16 kHz 16-bit mono PCM; ARMOR-SERVER uses it to hand the wall panel an alarm said aloud. It understands nothing, carries out nothing and keeps nothing; without the program it answers 501. Tests: 118 (before 114).
- **The layout of the README is checked in the CI:** the validator runs the shared `tools/universal_readme_check.py` and fails when the README differs from the universal layout.
- **The pictures of the README come from shared tools:** `tools/make_architecture.py` draws `images/architecture.svg` from `docs/architecture.json` and `tools/make_structure.py` draws the Repository Structure (the text tree and the animated picture) from `docs/structure.json`; both measure every text, and `--check` fails when a picture, its description or the code it points to disagree. They are vendored from ARMOR-COMMON like the shared CI checks.

## [0.3.1] - Silencing by voice can require a PIN or a second turn

- **Silencing by voice can require a PIN or a second turn:** a policy sent by the server (`policy.silence_confirmation`: `off` by default, `pin` or `double_turn`; the `X-Armor-Policy` header on `/v1/turn`, a `policy` field on `/v1/command`) makes the first "silence" ask for the spoken PIN or for a yes. Without a policy nothing changes; an unreadable one counts as the second turn. The PIN (`ARMOR_VOICE_SILENCE_PIN`) is spoken in the eight languages, compared in constant time, never logged, kept or echoed back, three wrong ones lock silencing for every panel for five minutes, and with no PIN set up it fails closed. The contract is in `docs/SILENCE_POLICY.md`. Tests: 114 (before 83).
- The repository has a security policy, a code of conduct, a contributing guide and a support file.
- The banner follows the animated style of the ecosystem banners, with the name, the kind and the technologies of the project.
- SAFETY.md lists the fifteen intents (ten that ask, five that do) with their confirmation, names Portuguese among the languages, and has a section on the wall-panel turn (`/v1/turn`): untrusted text, size and time limits, spoken confirmation only for arming, nothing kept, loopback only and no identity of the speaker yet.

## [0.3.0] - Each panel keeps its own question when it comes through the server

- The question a panel was asked is remembered under the name the server gives it (`X-Armor-Client`, sent by the voice route of ARMOR-SERVER that the wall panel uses), not under the address the request came from, which for every panel is the server's own. Without the header it is the address, as before. Tests: 54 (before 53).

## [0.2.9] - A confirmation that is understood in every language, and turns that cannot disagree with the panel

- **"Yes" and "no" are recognised the way the commands are:** the spoken answer is normalised (accents, full stops of every script, polite words) before it is compared, so "Yes, please", "Sí, por favor", "はい。" and "是。" confirm, and a "no thanks" cancels. Before only a bare word with ASCII or Spanish punctuation did.
- **The panel and the house agree:** past nine seconds of listening nothing is asked of the server (the panel gives up at twelve), a question that took longer than the panel waits is not remembered, text longer than the server accepts is "I did not hear anything", and the audio of an answer is limited to what the panel can take once it is base64.
- **A speech engine gets a short environment** (PATH, HOME, LANG, TMPDIR, `ARMOR_VOICE_ENGINE_*`), not everything minus the names that look like secrets; a WAVE of an engine that writes to a pipe (no length) is read to the end and one that is not 16 kHz 16-bit mono is refused.
- Two turns at most run at once (a third answers 503), a connection that stops talking is closed after fifteen seconds, a missing length is 411, and a transcript with bytes that are not UTF-8 no longer ends the JSON-lines program.
- **Windows:** the confirmation secret is read from `os.environ` (`os.environb` does not exist there, so the service could not start); a confirmation token cannot be valid for longer than it was issued for.
- The manifest and the documents say what this is: a CM5 service with HTTP and JSON lines (no Wyoming or JSON-RPC), eight languages, speech engines chosen by the installation, and `/v1/turn` documented. Tests: 53 (before 49).

## [0.2.8] - Portuguese, the eighth language

- The voice assistant understands and answers in Portuguese: every command (arm, disarm, status, silence, alarms, nodes, cameras, radar, solar, power, network, time, help, lights on and off), the yes and no of a confirmation and the sentences it says back.
- The tests check that Portuguese arms, disarms, asks and silences like the other languages and that the gateway answers in it.

## [0.2.7] - A turn endpoint with speech to text and text to speech commands, and orders tied to their speaker

- A `/v1/turn` endpoint takes a recording, runs the speech-to-text command, runs the order through the engine and answers with a recording made by the text-to-speech command.
- The commands, the server address and its token are set in the environment and run without the service's own secrets.
- A confirmation belongs to the user who asked for it and is refused for anyone else.
- Tests cover the turn, the engines and the confirmation by subject.

## [0.2.6] - Sturdier confirmation of spoken orders

- The confirmation of a spoken order is harder to replay or confuse, with tests.

## [0.2.5] - Fifteen commands instead of four

- **The package carries its `__version__`** (kept in step with the manifest by the shared version tool), so that the server's Services menu in Studio can show which version of the voice service runs.
- **Ten new commands**, each in the seven languages (3 or 4 phrases per language, `phrases.py`): the ones that *ask* - `alarms` (*how many alarms are there*), `nodes`, `cameras`, `radar` (*is anyone there*), `solar` (*how is the battery*), `electrical` (*how much power am I using*), `network` (*do I have internet*), `time` (*what time is it*) and `help` (*what can I do*) - which change nothing and need no confirmation, and `lights_on` and `lights_off`, which the server carries out with the session of the person. Arm and disarm are still the only ones confirmed in a second turn.
- The phrases now live in one table and are normalised when the module loads with the same function that normalises what is heard, so they cannot drift apart (a test checks that every phrase of every language is understood as its own command, that none means two, and that no half of a phrase is enough). 36 tests.
- **A confirmation that could still be replayed is never forgotten to make room.** The nonces of tokens that have expired are the ones dropped (an expired token is refused on its own); when too many unexpired ones are kept at once, the new token is refused instead of an old nonce being pushed out. A test floods the signer and checks that the first token is still refused as a replay.
- **The package carries its `__version__`**, so that the server's Services menu can show which version of the voice service runs.

## [0.2.4] - A local HTTP service, for the server to ask

- **`python -m armor_voice_ai.service`:** the same closed gateway as a small HTTP service - `POST /v1/command` with `{text, language?, confirmation?}` and `GET /healthz` - that listens on the loopback address only (it refuses to start on another one without `--allow-remote`), wants a token in `X-Armor-Voice-Token` (at least 16 characters, from `ARMOR_VOICE_TOKEN` or a `--token-file`), takes at most 2 KB, never logs what was said and signs the confirmations with `ARMOR_VOICE_CONFIRM_SECRET`. It only decides: ARMOR-SERVER asks it and carries out what is accepted. 5 new tests.

## [0.2.3] - Seven languages, and more polite words in Spanish

- **Phrases in German, French, Italian, Japanese and Chinese** for `arm`, `disarm`, `status` and `silence`, next to English and Spanish. It is still a closed allow-list: a test checks that every phrase is written in its own normal form (or it could never match) and that no phrase means two intents.
- **More polite words** are dropped before a phrase is compared: `oiga`, `venga`, `bueno`, `vale` (Spanish), `bitte` (German), `s'il vous plaît`, `svp` (French), `per favore`, `per piacere` (Italian); a filler alone never makes an unknown phrase known.
- **The answer is spoken in the language asked for:** an optional `language` field of the request (`en`, `es`, `de`, `fr`, `it`, `ja`, `zh`; English when it is absent; anything else is a malformed request). New tests: 7.


## [0.2.2] - What used to go unsaid is now in the log

- **Audit file:** when a decision's line cannot be written, a warning says so (on stderr: stdout is the protocol of the gateway).
- **Confirmation secret:** when `ARMOR_VOICE_CONFIRM_SECRET` is not set and a random one is used, a warning says that the pending confirmations are lost when the process stops.


## [0.2.1]

- A GitHub Actions CI baseline (`.github/workflows/ci.yml`): validates the manifest, the version, CHANGELOG.md's heading, the seven README translations' structure and its own local Markdown links, then runs this project's real build/test through `tools/armor_project_tool.py build-test .` (vendored from ARMOR-COMMON, alongside `tools/armor_ci_validate.py` and `tools/_armor_readme_parity.py`, which do the manifest/docs checking).

## [0.2.0]

- Closed intent allow-list, service-signed single-use confirmation for arm and disarm, and a hash-only audit.
- 20 tests.

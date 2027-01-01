# Voice safety

Speech recognition is **untrusted input**. This service never forwards spoken
text as a shell command or a device command; it turns a transcript into one of
sixteen known intents or refuses it.

## What is understood

Transcripts are normalised (Unicode NFKC, lower case, no accents, punctuation or
polite filler such as "please" or "por favor") and must then equal a known phrase
in English, Spanish, German, French, Italian, Portuguese, Japanese or Chinese. Anything else, anything over 200 characters and any phrase
that could mean two intents is *not understood*.

| Intent | Kind | Meaning | Confirmation |
|---|---|---|---|
| `status` | asks | Ask for the system state | no |
| `alarms` | asks | Ask for the alarms that are active | no |
| `nodes` | asks | Ask for the state of the nodes | no |
| `cameras` | asks | Ask for the state of the cameras | no |
| `last_camera` | asks | Ask which camera saw movement last (the server answers from its latest camera alarm) | no |
| `radar` | asks | Ask for the state of the radars | no |
| `solar` | asks | Ask for the state of the solar system | no |
| `electrical` | asks | Ask for the electrical consumption | no |
| `network` | asks | Ask for the state of the network | no |
| `time` | asks | Ask for the time | no |
| `help` | asks | Ask what can be said | no |
| `silence` | does | Silence (acknowledge) the alarms | text route: as the silence policy says; panel turn: **yes** |
| `lights_on` | does | Turn the lights on | text route: no; panel turn: **yes** |
| `lights_off` | does | Turn the lights off | text route: no; panel turn: **yes** |
| `arm` | does | Arm the perimeter | **yes** |
| `disarm` | does | Disarm the perimeter | **yes** |

The eleven that *ask* change nothing. The five that *do* are carried out by ARMOR-SERVER, not by this service: for a written command with the session of the person who asked, and for a turn of the wall panel with the operator token of the installation (a panel is not a person).

## The confirmation turn

Arming and disarming need an explicit second turn, and the confirmation is
something the **service** issues, not something the caller states:

1. The first turn returns no acceptance and a `confirmation_token`.
2. The second turn must echo that token for the same intent within 30 seconds.
3. The token is signed (HMAC-SHA-256) with a secret the caller does not have, so it
   cannot be forged, altered or moved to another intent; it works once (a replay is
   refused) and it dies with the process unless `ARMOR_VOICE_CONFIRM_SECRET` is set.

A request that carries the old `confirmed: true` flag is refused. A later
deployment may add authenticated speaker or physical confirmation, but must not
remove this confirmation without a documented risk review.

## The wall-panel turn (`POST /v1/turn`)

The wall panel sends the audio of one turn; the service turns it into text with the configured speech engine and hands the text to the same gate as any other transcript. The safety
rules of that route are:

* **Nothing is trusted from the audio.** The text that comes out of the speech engine is *untrusted input*: it is normalised and must equal one of the known phrases, exactly as above.
  The engines are programs run without a shell, with a short environment, reading the audio from the standard input.
* **Bounded by size and time.** At most 480 000 bytes of 16 kHz 16-bit mono audio (411/413 otherwise, 415 for another type), a language the service knows (422), at most two turns at
  once (503). If the speech engine takes so long that the server was not asked in time, the answer is 504 and **nothing is executed**: past nine seconds no order is sent, and the
  panel gives up after twelve. An order that was sent in time and got no answer is said to be of unknown result, never failed.
* **Confirmation is spoken.** The panel has no keyboard, so the service remembers the question it asked this client for half a minute and takes the next turn that says *yes* (in the
  language of the panel) as the confirmation and the next that says *no* as a refusal. The question before arming or disarming names the action, because a recogniser can hear one for
  the other.
* **Disarming from the panel follows the server's policy.** It is done only when the turn carries `panel_disarm: voice` in `X-Armor-Policy`, which ARMOR-SERVER sends unless a PIN is
  asked to disarm (`voice.disarm_pin_required`, or `alarm.disarm_pin` `always`). Without it, with any other value or with a header that cannot be read, the turn says that disarming
  needs the PIN on the screen and the server is not asked. With it, **anybody who can be heard near the microphone can disarm**: nothing recognises the voice of a person.
* **Nothing is kept.** The audio is not stored, and the audit line carries a keyed digest of the text, never the text.
* **Not on the network in clear.** The service listens on the loopback only: either a proxy of the server forwards the turn, or `--allow-remote` is used behind TLS. The token and the audio
  must not cross the network in clear.
* **No identity of the speaker yet.** The server sends which panel spoke (`X-Armor-Panel`) and the service passes it back with the order, so it is written down; no person is
  recognised, and the server decides with the operator token it was given.
* **One question at a time.** A panel has at most one question waiting; any new thing said drops it.

## Silencing by voice

On the text route "silence" is accepted at once unless the installation asks for more, and the panel turn always reads it back and waits for a yes: ARMOR-SERVER can send a policy that requires a spoken PIN or a second confirming turn (see `SILENCE_POLICY.md`). The PIN is never logged, kept or
echoed back, wrong guesses are limited, and a policy that is present but unreadable counts as the second turn.

## What is recorded

With `--audit-file`, one line per decision: time, intent, outcome and a keyed
digest (HMAC-SHA-256) of the transcript. **Never audio and never the raw text**,
so the log shows what was decided without keeping what was said. A plain SHA-256
of a phrase taken from a list of a couple of hundred can be found by trying them
all, so the digest is keyed: `ARMOR_VOICE_AUDIT_KEY` (16 or more characters) keeps
the digests comparable across restarts, and without it each run has its own key.
`ARMOR_VOICE_AUDIT_TRANSCRIPT` chooses what is kept: `hmac` (the default), `sha256`
(the plain digest of before, field `transcript_sha256`) or `none` (nothing; also
what an unknown value means).

## What this service does not do

It does not arm, disarm or silence anything: an accepted decision is a
recommendation to ARMOR-SERVER, which still authenticates and authorises the
action. Speech recognition and synthesis engines are deployment choices and are
not part of this repository yet.

## Two kinds of command

The closed list has sixteen commands (`phrases.py`), of two kinds. The ones that **ask** - the state, the alarms, the nodes, the cameras, the radars, the solar system, the
consumption, the network, the time, the help - change nothing and need no confirmation. The ones that **do** are *arm* and *disarm* (they change the security state, so they are
confirmed in a second turn with a signed, single-use token), *silence* (acknowledges the alarms) and the *lights* (on and off). The gateway only decides which command a phrase
is: the server carries each out (with the session of the person who asked, or the operator token for a panel), writes it in the audit trail and says what it did in their language. A phrase that is not exactly one
of them, or that could be two, is not understood.

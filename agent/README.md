# Profound Agent (Open Dental, on the clinic's computer)

A small Windows program that connects the clinic's Open Dental to the Profound server **without Open Dental's
cloud** (`api.opendental.com` and the eConnector). It talks to Open Dental's **API Service**, which runs on the
clinic's own server, and calls the Profound server itself, so the clinic needs no open port.

```
Profound server  <── the agent calls out (HTTPS) ──  Profound Agent  ──>  Open Dental API Service (port 30223)
                                                    (clinic's server)       on the same computer
```

## What it does

- **Runs the server's Open Dental requests at the clinic**: bookings, moves, reads, everything the server does
  today. The server puts each request in a queue; the agent takes it, sends it to the API Service on its own
  computer, and returns Open Dental's answer.
- **Tells the server when something changes**: every 5 seconds it asks the API Service which appointments changed
  and sends them to the server's existing Open Dental address, the way Open Dental's own events do. Every minute it
  also looks for deleted appointments.

Its only contact with Open Dental's cloud is the API Service's own key check, which lasts six hours.

## Reads without the API Service: the clinic's database (read-only)

The API Service checks its keys with Open Dental's servers when it starts and every six hours. If Open Dental's
servers are down longer than that, the API Service stops answering. So the agent also reads Open Dental's database
directly, with a user that can **only read** (Open Dental allows third parties to read; writes only go through the
API).

- **Reads** (appointments, patients, procedures, payments, chairs, providers, schedules, changes, deletions): the
  API Service as usual; **the database when the API Service can't answer** (`"database_reads": "fallback"`). After
  a failed read, the database answers reads for 5 minutes before the API Service is tried again.
  `"first"` reads from the database always; `"off"` never uses it.
- **The change watcher** (every 5 s) and the deletion check read the database whenever it's set up.
- **Writes** (bookings, moves, cancellations) always go through the API Service, never the database.

### Read-only database user (made by itself)

At its first start (`run` or `check`), when `agent.json` has no database user, the agent makes it **by itself**:

1. It reads the database login Open Dental itself uses on this computer, from Open Dental's own settings file
   (`FreeDentalConfig.xml` in the Open Dental folder, or the API Service's / eConnector's `OpenDentalWebConfig.xml`).
   Usually `root` with no password. The login is used once, never saved, sent or logged.
2. It makes the user `profound_ro` with `SELECT` only and a long random password, and saves it in `agent.json` and in
   `agent_database.json` next to it.
3. A new install file downloaded from the dashboard keeps that user (read from `agent_database.json`): no new step.

It can't when Open Dental keeps its password scrambled (`MySQLPassHash`; the agent never decodes it). Then the log
says so, the agent works through the API Service only, and Profound runs this once on that computer:

```
.\ProfoundAgent.exe setup-database
```

It asks for a database administrator's login (typed hidden, never saved). Then `check` shows "Open Dental's
database can be read" and "the database user can only read".

### Check the database's answers against the API Service

```
.\ProfoundAgent.exe compare
```

The same reads from both, side by side. It prints `SAME` or `DIFF` per read, with field **names** only (never patient
data). Send the `DIFF` lines to Profound before relying on the database.

## Online bookings when Open Dental can't be written

A booking is saved in GHL first (the patient is booked, the slot is held), then written into Open Dental. When
Open Dental can't be written, the server keeps trying (after 2, 5 and 15 minutes, then every 15 minutes) and:

- the clinic's **Problems** screen shows **"Online booking waiting"** with the patient's name, phone and email;
- after 30 minutes, Profound's server-alert email says how many bookings are waiting (no patient details);
- once it's written, the entry goes away by itself. If the front desk entered it by hand at the same time and chair,
  it's linked, not added twice;
- if someone took that time in Open Dental meanwhile, the online booking is cancelled (the usual rule) and the
  Problems screen says **"Online booking cancelled"**: call the patient.

## Server settings (per clinic, on the dashboard's Agent tab)

A Profound admin opens the clinic's **Agent** tab (Open Dental clinics):

1. **Make the agent token.** It's random, kept encrypted in the dashboard's store (Supabase), and never shown. The
   route stays `cloud`, so nothing changes for the clinic yet.
2. **Download agent.json.** Everything is filled in (server, clinic, token, both keys) except the read-only database
   user, which the agent makes by itself at its first start. Each download is recorded in the Activity log.
3. Once the agent runs at the clinic, the tab shows **Online**, its computer and version.
4. **Switch the route:** `agent` (only once it's online) or `agent_then_cloud` (the cloud while the agent is offline).

The Overview shows **Agent offline** (amber) and the watchdog emails Profound when an agent on route `agent` or
`agent_then_cloud` hasn't been heard from for 10 minutes. **Make a new token** (type the id to confirm) if
agent.json was shared by mistake: the installed agent is refused until it gets the new file.

A clinic added from the dashboard restarts by itself to use a change; a clinic set up on Render uses it from its
next restart (Manual Deploy). The old Render variables `<ID>__AGENT_TOKEN` and `<ID>__CFG_OPENDENTAL_ROUTE` still
work and win while they're there: the tab says so and copies the same token into the store, then delete them on
Render.

## Build the program (on your Windows computer)

```
agent\build.cmd
```

This makes `agent\dist\ProfoundAgent.exe` (Python is included in the file), plus `agent.example.json` and
`ProfoundAgentService.xml` next to it.

## Try it on your own Open Dental first

1. **API Service running.** In Open Dental: Tools > Misc Tools > Service Manager. `OpenDentalAPIService` should
   be there and running. It is installed with Open Dental 24.3.61, 24.4.33, 25.1.2 or later when the API is used.
   The key must be enabled: Setup > Advanced Setup > API.
2. **Settings.** In `agent\dist`, copy `agent.example.json` to `agent.json` and fill in: `clinic` (the clinic id on
   the server), `agent_token`, `developer_key`, `customer_key` (the key of that Open Dental). Leave `opendental` as
   it is.
3. **Check.** In a Command Prompt in `agent\dist`:
   ```
   ProfoundAgent.exe check
   ```
   Every line should say `OK`. A `FAIL` line says what to fix.
4. **Read-only database user:** made by itself at the first start (see above); `setup-database` only if the log asks for it. Then `check` again, then
   `ProfoundAgent.exe compare`.
5. **Look without sending.** Change an appointment in Open Dental, then:
   ```
   ProfoundAgent.exe once
   ```
   It lists the appointments changed in the last hour (only numbers). It sends nothing.

## If the API Service shows "Running" but doesn't answer

Found on a real computer (Dec 14): the service was "Installed, Running" in Service Manager, but nothing listened on
port 30223. Its log (`C:\Program Files (x86)\Open Dental\OpenDentalAPIService\Logger\APIService`) repeated
"Entering InitDatabaseConnection" every 11 seconds, because its settings file `OpenDentalWebConfig.xml` was missing.
Without it the service can't reach the database and never opens its port.

The fix, in PowerShell as administrator:

```
Copy-Item "C:\Program Files (x86)\Open Dental\OpenDentalEConnector\OpenDentalWebConfig.xml" "C:\Program Files (x86)\Open Dental\OpenDentalAPIService\OpenDentalWebConfig.xml"
Restart-Service OpenDentalAPIService
netstat -ano | findstr ":30223"
```

`ProfoundAgent.exe check` spots this case and prints the same fix.

- The first answer after the service starts can take a while, because it checks the keys with Open Dental once
  (then good for six hours). `check` waits and tries once more.
- Use `127.0.0.1` rather than `localhost` in `agent.json`: some computers refuse localhost's IPv6 address.

## Install at a clinic (one double-click)

1. On the dashboard's **Clinic computer** tab: **Start the setup**, then **Download the install file** (`agent.json`).
2. On the clinic's Open Dental computer, put `ProfoundAgent.exe` and the install file in the same folder (for example
   both in Downloads).
3. Double-click `ProfoundAgent.exe` and say **Yes** when Windows asks for permission.

It then, by itself:
- copies the program and the install file to `C:\ProgramData\ProfoundAgent` (administrators only) and deletes the
  install file from Downloads (it holds the clinic's keys)
- fixes Open Dental's API Service when its settings file is missing
- makes the read-only database user with Open Dental's own login. Only if Open Dental keeps its database password
  scrambled, it asks for it once (hidden, used once, never saved or sent); Enter skips it
- installs the Windows service **Profound Agent** (starts with Windows, after the API Service, restarts itself,
  nobody needs to be signed in) and starts it
- checks it reached Profound's server, and says in plain words what's done

The tab then shows **Connected**. Double-clicking a newer `ProfoundAgent.exe` (or with a new install file) updates it
and keeps the database user. To remove it, in an administrator Command Prompt:
`C:\ProgramData\ProfoundAgent\ProfoundAgent.exe uninstall`.

`build.cmd` downloads WinSW v2.12.0 (`WinSW-x64.exe`, which runs the agent as a service) once and packs it inside
`ProfoundAgent.exe`.

## The right computer (Dec 20)

The program belongs on the computer holding Open Dental's data (it's on whenever Open Dental works). The installer
reads Open Dental's own settings on the computer it runs on (`FreeDentalConfig.xml`, else the API Service's /
eConnector's `OpenDentalWebConfig.xml`, `<ComputerName>`). If that's another computer, it says so by name and asks:

- **Install it there for me (Y):** an administrator login for that computer is asked (used once, never saved). The
  program and the install file are copied to `\\<computer>\C$\ProgramData\ProfoundAgentSetup` and Windows there
  runs the installer once through a one-time service (`ProfoundAgentSetup`, WinSW), which is removed after. The
  result is shown here. Windows often refuses this on small office networks (no domain), with file sharing off, or
  antivirus: then it says so.
- **Otherwise (N, or refused):** plain steps: copy the extracted folder to that computer (USB stick or a shared
  folder), double-click the program there, delete the copies.

`ProfoundAgent.exe install --here` installs on this computer anyway (Profound only).

## Computer health (Dec 20)

Every minute the program reports (agent/health.py, `POST /agent/health`): Open Dental's API Service running, Open
Dental's data readable, disk and memory, a Windows restart waiting, its clock. What happened while it was off is
worked out at the next start: shut down properly, the program stopped (an update), lost power or crashed (Windows
events 41 / 6008), restarted without a proper shutdown, the program stopped by itself, asleep, no internet. Events
wait in `health_outbox.json` until the server has them.

On the dashboard's Clinic computer tab: "Checks on the computer", "What happened", and **Send details to Profound**
(the computer sends its last log lines and settings, no keys, passwords or patient details, downloadable as a text
file). The Overview's "Computer offline" says why (shut down properly, or no goodbye). Emails only for problems while
the computer is on, after 10 minutes (API Service stopped, data unreadable, disk almost full) and a clock 5+ minutes
off. Never for a normal shutdown.

## Updates (by itself)

The installed program looks for a newer version 2 minutes after it starts and then every hour.

1. Build: `agent\build.cmd` also makes `agent\dist\ProfoundAgent-<version>.exe`.
2. On the dashboard (Admin > **Clinic program**), upload that file. Only a newer version is taken; the page lists
   each clinic computer with its version ("Up to date" / "Updating within the hour").
3. Each agent downloads it from its own clinic address (with its token), checks its SHA-256, renames itself to
   `ProfoundAgent.old.exe`, puts the new one in place and ends with code 3; the Windows service starts the new one.
   The old file is removed at the next start. A download that doesn't match is never used.

Windows doesn't warn about these updates (they aren't browser downloads), so no code-signing certificate is needed.
Only the first install shows "Windows protected your PC": **More info > Run anyway**. `"auto_update": false` in
`agent.json` turns updates off. If a new version ever fails to start, put `ProfoundAgent.old.exe` back as
`ProfoundAgent.exe` and restart the service.

The program is built "run as administrator": double-clicking it shows Windows' permission box at once (one window).
`check`, `compare` and `setup-database` then run in a window of their own that stays open until Enter.

## Logs

`agent.log` in the agent's folder (1 MB, 5 old files kept). It holds appointment numbers and paths only: no keys,
no patient names.

## Still to do

- (Optional) Sign `ProfoundAgent.exe` so the first install doesn't show the SmartScreen warning: decided against
  for now (Dec 15); updates don't need it.
- Store the keys encrypted by Windows instead of in `agent.json`.

## The program's own moves

Open Dental moves an appointment by way of its Unscheduled List, which the server reads as a cancellation. While the
program moves one (`Agent.run_move`, `own_moves.py`), it tells the server nothing about that appointment and answers
reads with how it was; the server hears once, when the move is finished. A move that stops halfway shows on the
dashboard's Problems screen ("Move not finished") until the clinic puts the appointment back, breaks it or deletes it.

## Writing without Open Dental's API (0.6.0)

The installer asks for one of the clinic's own Open Dental users. With it, Open Dental itself does the writes on a desktop
nobody sees (`hidden_od.py` + `odbridge/ProfoundOD.exe`, both packed into `ProfoundAgent.exe` by `build.cmd`):

- One hidden Open Dental starts with Windows and is kept running. The server sends whole jobs (`/profound/job`).
- Everything is in `C:\ProgramData\ProfoundAgent\od`: the program, the two sign-ins (encrypted for that computer) and its log
  `odbridge_serve.log`.
- Skipped (Enter) or not given: writes go to Open Dental's API Service, as before. Run the installer again to add or change it.
- After two refused sign-ins it tries only once an hour, so Open Dental doesn't lock the clinic's account.
- To build while a hidden Open Dental runs from the project folder: `agent\odbridge\ProfoundOD.exe ui-serve stop` first.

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

### Read-only database user

On the clinic's main computer, in `agent\dist` (or the agent's folder):

```
.\ProfoundAgent.exe setup-database
```

It asks once for a database administrator's login (often `root` and the MySQL password Open Dental uses; typed
hidden, never saved), makes the user `profound_ro` with `SELECT` only, gives it a long random password and writes
both into `agent.json`. Then `check` shows "Open Dental's database can be read" and "the database user can only read".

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
   user, which `setup-database` adds. Each download is recorded in the Activity log.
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
4. **Read-only database user** (recommended): `ProfoundAgent.exe setup-database`, then `check` again, then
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

## Install at a clinic (as a Windows service)

1. Make a folder `C:\ProgramData\ProfoundAgent`. Put `ProfoundAgent.exe`, `agent.json` and
   `ProfoundAgentService.xml` in it.
2. Download WinSW v2.12.0 (`WinSW-x64.exe`) from https://github.com/winsw/winsw/releases, put it in the same folder
   and rename it `ProfoundAgentService.exe`.
3. Let only administrators read the folder (it holds the clinic's key), in an administrator Command Prompt:
   ```
   icacls C:\ProgramData\ProfoundAgent /inheritance:r /grant:r Administrators:F SYSTEM:F
   ```
4. Install and start:
   ```
   cd C:\ProgramData\ProfoundAgent
   ProfoundAgent.exe check
   ProfoundAgentService.exe install
   ProfoundAgentService.exe start
   ```
   It starts with Windows (after the API Service), restarts itself if it stops, and needs nobody signed in.
5. On the dashboard's Agent tab it shows **Online**: switch the route there.

## Logs

`agent.log` in the agent's folder (1 MB, 5 old files kept). It holds appointment numbers and paths only: no keys,
no patient names.

## Still to do

- Sign `ProfoundAgent.exe` (Azure Artifact Signing, in Profound's name) so Windows SmartScreen and antivirus
  programs trust it.
- Make an installer and add self-updating.
- Store the keys encrypted by Windows instead of in `agent.json`.

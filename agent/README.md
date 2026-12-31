# Profound Agent (Open Dental, on the clinic's computer)

A small Windows program that connects the clinic's Open Dental to the Profound server **without any Open Dental API**: no
cloud (`api.opendental.com`), no eConnector, no API Service. It calls the Profound server itself, so the clinic needs no
open port.

```
Profound server  <── the agent calls out (HTTPS) ──  Profound Agent  ──>  reads: Open Dental's database (read-only user)
                                                                     ──>  writes: Open Dental itself, on a hidden desktop
```

## What it does

- **Reads for the server** (appointments, patients, procedures, payments, chairs, providers, schedules) from Open Dental's
  database, with a user that can **only read** (`od_db.py`).
- **Writes for the server**: whole jobs done by Open Dental itself, signed in as one of the clinic's own users
  (`hidden_od.py`, see "Writing without Open Dental's API").
- **Tells the server when something changes**: every 5 seconds it looks which appointments changed. Every minute it also
  looks for deleted appointments.

### Read-only database user (made by itself)

At its first start (`run` or `check`), when `agent.json` has no database user, the agent makes it **by itself**:

1. It reads the database login Open Dental itself uses on this computer, from Open Dental's own settings file
   (`FreeDentalConfig.xml` in the Open Dental folder, or the API Service's / eConnector's `OpenDentalWebConfig.xml`).
   Usually `root` with no password. The login is used once, never saved, sent or logged.
2. It makes the user `profound_ro` with `SELECT` only and a long random password, and saves it in `agent.json` and in
   `agent_database.json` next to it.
3. A new install file downloaded from the dashboard keeps that user (read from `agent_database.json`): no new step.

It can't when Open Dental keeps its password scrambled (`MySQLPassHash`; the agent never decodes it). The setup then asks
for the database's password once (hidden, never saved).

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
2. **Download agent.json.** Everything is filled in (server, clinic, token; no Open Dental key) except the read-only database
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

1. Build it, then run `agent\dist\ProfoundAgent.exe`: the setup installs it, as at a clinic.
2. `C:\ProgramData\ProfoundAgent\ProfoundAgent.exe check` (administrator): every line should say `OK`.
3. **Look without sending.** Change an appointment in Open Dental, then `ProfoundAgent.exe once` lists the appointments changed
   in the last hour (only numbers). It sends nothing.

## Install at a clinic (one double-click)

1. On the dashboard's **Clinic computer** tab: **Start the setup**, then **Download the install file** (`agent.json`).
2. On the clinic's Open Dental computer, put `ProfoundAgent.exe` and the install file in the same folder (for example
   both in Downloads).
3. Double-click `ProfoundAgent.exe` and say **Yes** when Windows asks for permission.

It then, by itself:
- copies the program and the install file to `C:\ProgramData\ProfoundAgent` (administrators only) and deletes the
  install file from Downloads (it holds the clinic's keys)
- makes the read-only database user with Open Dental's own login. Only if Open Dental keeps its database password
  scrambled, it asks for it once (hidden, used once, never saved or sent)
- asks which of the clinic's Open Dental users to sign in as, and the password. There's no way around it: without it
  nothing is installed, and a program that was running before goes on as it was
- installs the Windows service **Profound Agent** (starts with Windows, restarts itself,
  nobody needs to be signed in) and starts it
- checks it reached Profound's server, and says in plain words what's done

The tab then shows **Connected**. Double-clicking a newer `ProfoundAgent.exe` (or with a new install file) updates it
and keeps the database user. To remove it, in an administrator Command Prompt:
`C:\ProgramData\ProfoundAgent\ProfoundAgent.exe uninstall`. The Oryx sign-ins saved on that computer go too, of every
Windows user (0.7.11; before, they stayed when a person uninstalled).

**Signing in to Oryx (0.7.13):** in two fields of our own, inside the setup the first time, later in the small box at the bottom
right. The box can't be closed, comes back when something covers it, and only goes once Oryx says somebody is signed in. One
press is one try. When Oryx asks something else (a code), its own page is shown.

**One copy only (0.7.12):** WinSW's own log could end WinSW and leave the program running without its service, and Windows then
started another copy (four at once on Dec 30). WinSW keeps no log any more, and the program ends older copies when it starts.

**A clinic removed in the dashboard (Dec 27, 0.7.6):** with "Also remove the Profound program" ticked, the program removes
itself within a few minutes, or when the computer is on again. The server answers it 410 (`agent_removal.py`), it asks once
more, and hands over to a Windows task ("Profound Agent Removal", a copy of the program in `Program Files`), which stops the
service, deletes everything and then itself. A clinic that still exists, or a program installed later, is never touched. The
two database users (`profound_ro`, `profound_od`) stay in Open Dental's database: removing them needs its admin login.

`build.cmd` downloads WinSW v2.12.0 (`WinSW-x64.exe`, which runs the agent as a service) once and packs it inside
`ProfoundAgent.exe`.

## The right computer (Dec 20)

The program belongs on the computer holding Open Dental's data (it's on whenever Open Dental works). The installer
reads Open Dental's own settings on the computer it runs on (`FreeDentalConfig.xml`, else an API Service's /
eConnector's `OpenDentalWebConfig.xml` when there is one, `<ComputerName>`). If that's another computer, it says so by name
and gives plain steps: copy the extracted folder there (USB stick or a shared folder), double-click the program there,
delete the copies. It can't be installed from here: the clinic signs in to Open Dental on the computer that keeps it.

`ProfoundAgent.exe install --here` installs on this computer anyway (Profound only).

## Computer health (Dec 20)

Every minute the program reports (agent/health.py, `POST /agent/health`): the hidden Open Dental ready, Open
Dental's data readable, disk and memory, a Windows restart waiting, its clock. What happened while it was off is
worked out at the next start: shut down properly, the program stopped (an update), lost power or crashed (Windows
events 41 / 6008), restarted without a proper shutdown, the program stopped by itself, asleep, no internet. Events
wait in `health_outbox.json` until the server has them.

On the dashboard's Clinic computer tab: "Checks on the computer", "What happened", and **Send details to Profound**
(the computer sends its last log lines and settings, no keys, passwords or patient details, downloadable as a text
file). The Overview's "Computer offline" says why (shut down properly, or no goodbye). Emails only for problems while
the computer is on, after 10 minutes (Open Dental not signed in, data unreadable, disk almost full) and a clock 5+ minutes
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
- The sign-in is required (Patrice, Dec 22). To change the sign-in, run the installer again.
- After two refused sign-ins it tries only once an hour, so Open Dental doesn't lock the clinic's account.
- To build while a hidden Open Dental runs from the project folder: `agent\odbridge\ProfoundOD.exe ui-serve stop` first.

## The Oryx window (agent/oryx, only reads)

`ProfoundOryx.exe` shows the clinic's Oryx in a window; a person signs in there, and the program reads Oryx as that person.
It changes nothing in Oryx. The program and the server know it (`agent/oryx_window.py`, `pms/oryx/window.py`): with
`"pms": "oryx"` and `"office": "abc.myoryx.ca"` in agent.json the program keeps the window running (`ProfoundOryx.exe serve`) and
answers the server's questions from it: a day, a patient's appointments, the chairs, and nothing else. At a clinic the program is a Windows service, which has no screen:
`ProfoundOryx.exe host` then starts the window on the screen of whoever is signed in to Windows. The setup (the same `ProfoundAgent.exe`,
with an Oryx clinic's install file next to it) has no Open Dental steps; the clinic signs in to Oryx in the small box at the bottom right.
- As the service will run it, without installing anything (PowerShell as administrator): `python tools\oryx_window_check.py abc.myoryx.ca --service`.

Of each appointment only what `cut()` in `oryx_page.js` lists leaves Oryx's page: never medical history, medicines or notes.

- Try all of it on this computer, without GHL or the live server: `python tools\oryx_window_check.py abc.myoryx.ca --patient 18474`.
- **Writing into Oryx (0.7.18):** jobs find or create a patient, book (with the treatment and a note), move, confirm and cancel (`oryx/oryx_page.js`, "writing"), only for the
  test patients until Patrice says otherwise. The server sends them only with `ORYX_WRITES` = `test` (`pms/oryx/bookings.py`). Try it: stop the
  service (`Stop-Service ProfoundAgent`, PowerShell as administrator), then `python tools\oryx_write_check.py abc.myoryx.ca --patient 18474`
  (the jobs) or `python tools\oryx_booking_check.py abc.myoryx.ca --patient 18474` (the server's whole booking path, with a pretend GHL),
  then `Start-Service ProfoundAgent`.

- Build: `agent\oryx\build.cmd` (downloads Microsoft's WebView2 files once).
- Look: `agent\oryx\ProfoundOryx.exe look --office abc.myoryx.ca --day 2027-11-25`. It counts today and the next four days,
  and watches today and the days given with `--day` for changes. What it saw (counts, never names) is below the page and in `Profound Oryx look.txt` on the Desktop.
- Hidden, as at a clinic: `agent\oryx\ProfoundOryx.exe hidden --office abc.myoryx.ca --day 2027-11-25`. Nothing shows. Only when
  a person has to sign in, a small box opens at the bottom right (see "Signing in to Oryx"). It can't be closed, only moved.
  `agent\oryx\ProfoundOryx.exe stop` ends it.
- The sign-in typed in the box is kept once Oryx accepted it (`%LOCALAPPDATA%\Profound\Oryx\signin.dat`, encrypted by Windows for
  that Windows user, never sent to our server) and used when Oryx signs us out: one try, then the box opens again.
- Sign this computer out again, and forget the saved sign-in: `agent\oryx\ProfoundOryx.exe forget`.
- Tests: `python run_tests.py oryx`.

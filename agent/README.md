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

## Server settings (per clinic, on Render)

| Setting | Value |
|---|---|
| `<ID>__AGENT_TOKEN` | a long random text; the same text goes in the agent's `agent.json` |
| `<ID>__CFG_OPENDENTAL_ROUTE` | `cloud` (default, as before), `agent` (only the agent), or `agent_then_cloud` (the agent while it's online, otherwise the cloud) |

With only the token set (route still `cloud`), the agent can connect and its `check` passes, but the server keeps
using the cloud. Switch the route when the agent has been checked.

`/health` shows the agent's state (`online`, `seconds_ago`, `version`, `computer`) for clinics not on `cloud`.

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
4. **Look without sending.** Change an appointment in Open Dental, then:
   ```
   ProfoundAgent.exe once
   ```
   It lists the appointments changed in the last hour (only numbers). It sends nothing.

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
5. On Render, set the clinic's `CFG_OPENDENTAL_ROUTE`. `/health` should show `"online": true`.

## Logs

`agent.log` in the agent's folder (1 MB, 5 old files kept). It holds appointment numbers and paths only: no keys,
no patient names.

## Still to do

- Sign `ProfoundAgent.exe` (Azure Artifact Signing, in Profound's name) so Windows SmartScreen and antivirus
  programs trust it.
- Make an installer and add self-updating.
- Store the keys encrypted by Windows instead of in `agent.json`.
- Make the pairing code in the dashboard, and show the agent's status on the Overview.

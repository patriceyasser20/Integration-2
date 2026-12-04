"""Sends one test alert email with the ALERT_* settings (run it in the Render Shell):  python send_test_alert.py
Prints whether it was sent; never prints the password."""
import server_alerts

if not server_alerts.configured():
    print("Not set up: add ALERT_EMAIL_TO, ALERT_SMTP_USER and ALERT_SMTP_PASSWORD on Render (Environment), then "
          "redeploy.")
elif server_alerts.send("Test alert", "This is a test from the Profound Connector server's watchdog. If you can read "
                        "it, the alert emails work."):
    print("Sent to " + ", ".join(server_alerts.settings()["to"]) + ". Check the inbox (and spam).")
else:
    print("Not sent: see the line above (a wrong app password, or the mail server refused).")

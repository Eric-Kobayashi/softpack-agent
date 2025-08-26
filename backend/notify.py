from __future__ import annotations

import smtplib
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.application import MIMEApplication
from pathlib import Path
from loguru import logger


class EmailNotifier:
    """Send task status notifications via SMTP."""

    def __init__(self):
        self.sender_email = "softpack-agent@sanger.ac.uk"
        self.recipient_email = "softpack@sanger.ac.uk"
        self.smtp_server = "mail.internal.sanger.ac.uk"
        self.smtp_port = 25

    def _send_email(self, subject: str, body: str, attachment_path: str | None = None, sender_email: str | None = None, recipient_email: str | None = None) -> bool:
        try:
            msg = MIMEMultipart()
            msg["Subject"] = subject
            msg["From"] = sender_email or self.sender_email
            msg["To"] = recipient_email or self.recipient_email
            msg.attach(MIMEText(body, "plain"))

            if attachment_path:
                p = Path(attachment_path)
                if p.exists() and p.is_file():
                    with p.open("rb") as f:
                        part = MIMEApplication(f.read(), Name=p.name)
                    part["Content-Disposition"] = f'attachment; filename="{p.name}"'
                    msg.attach(part)
                else:
                    logger.warning("Attachment not found: {path}", path=str(p))

            with smtplib.SMTP(self.smtp_server, self.smtp_port, timeout=10) as server:
                server.send_message(msg)

            logger.info("Email sent: subject='{subject}' from='{frm}' to='{to}' attachment='{att}'", subject=subject, frm=(sender_email or self.sender_email), to=(recipient_email or self.recipient_email), att=attachment_path)
            return True
        except Exception as e:
            logger.exception("Failed to send email: {err}", err=e)
            return False

    def notify_success(self, package: str, branch: str, log_path: str | None = None, sender_email: str | None = None, recipient_email: str | None = None, sanger_id: str | None = None) -> bool:
        subject = f"Softpack: recipe creation attempt successful - {package}"
        pr_url = f"https://github.com/wtsi-hgi/spack-repo/compare/main...{branch}"
        who = f"{sanger_id}@sanger.ac.uk" if sanger_id else (sender_email or self.sender_email)
        body = (
            "Automated notification: a user attempted to create a new Softpack recipe.\n\n"
            f"User: {who}\n"
            f"Package: {package}\n"
            f"Branch: {branch}\n\n"
            f"Create a PR here: {pr_url}\n\n"
            f"Finished at: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
        )
        return self._send_email(subject, body, attachment_path=log_path, sender_email=sender_email, recipient_email=recipient_email)

    def notify_failure(self, package: str, branch: str, cycles: int = 3, log_path: str | None = None, sender_email: str | None = None, recipient_email: str | None = None, sanger_id: str | None = None) -> bool:
        subject = f"Softpack: recipe creation attempt failed - {package}"
        who = f"{sanger_id}@sanger.ac.uk" if sanger_id else (sender_email or self.sender_email)
        body = (
            "Automated notification: a user attempted to create a new Softpack recipe, but the attempt did not complete successfully.\n\n"
            f"User: {who}\n"
            f"Package: {package}\n"
            f"Branch: {branch}\n"
            f"Debug cycles attempted: {cycles}\n\n"
            f"Finished at: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
        )
        return self._send_email(subject, body, attachment_path=log_path, sender_email=sender_email, recipient_email=recipient_email)


_notifier: EmailNotifier | None = None


def get_notifier() -> EmailNotifier:
    global _notifier
    if _notifier is None:
        _notifier = EmailNotifier()
    return _notifier



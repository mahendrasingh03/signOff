import smtplib
from email.message import EmailMessage

from app.config import get_settings


class NotSent(Exception):
    """The message definitely did not go out, so trying again is safe."""


def send_email(to: str, subject: str, body: str) -> None:
    settings = get_settings()
    message = EmailMessage()  # rejects header injection through line breaks
    message["From"], message["To"] = settings.email_from, to
    message["Subject"] = " ".join(subject.split())
    message.set_content(body)
    try:
        smtp = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20)
    except (OSError, smtplib.SMTPException) as error:
        raise NotSent(f"Could not connect to the mail server ({type(error).__name__})") from error
    try:
        try:
            if settings.smtp_starttls:
                smtp.starttls()
            if settings.smtp_username:
                smtp.login(settings.smtp_username, settings.smtp_password)
        except (OSError, smtplib.SMTPException) as error:
            raise NotSent(f"The mail server refused sign-in ({type(error).__name__})") from error
        try:
            smtp.send_message(message)
        except (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused) as error:
            raise NotSent("The mail server refused the address") from error
    finally:
        smtp.close()

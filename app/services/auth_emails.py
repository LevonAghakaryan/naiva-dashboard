"""The texts of auth emails (Armenian). One layout: templates/emails/base.html + a plain-text copy."""
from __future__ import annotations

from jinja2 import Environment, FileSystemLoader, select_autoescape

from app.integrations.email_sender import Mail
from core.config import BASE_DIR, settings

_env = Environment(loader=FileSystemLoader(BASE_DIR / "templates" / "emails"), autoescape=select_autoescape())


def _mail(to: str, *, subject: str, preheader: str, title: str, intro: str, button: str, url: str,
          note: str) -> Mail:
    ctx = dict(app_name=settings.app_name, subject=subject, preheader=preheader, title=title, intro=intro,
               button=button, url=url, note=note, show_link=True)
    html = _env.get_template("base.html").render(**ctx)
    text = f"{title}\n\n{intro}\n\n{button}: {url}\n\n{note}\n\n— {settings.app_name}"
    return Mail(to=to, subject=subject, text=text, html=html)


def link(path: str, token: str) -> str:
    return f"{settings.public_base_url.rstrip('/')}{path}?token={token}"


def verify_email(to: str, name: str, token: str) -> Mail:
    hours = settings.email_verify_hours
    return _mail(
        to, subject=f"Հաստատիր email-ը · {settings.app_name}",
        preheader="Մեկ սեղմում, և հաշիվդ պատրաստ է",
        title=f"Բարև, {name} 👋",
        intro=f"Շնորհակալություն {settings.app_name}-ում գրանցվելու համար։ "
              "Սեղմիր կոճակը, որ հաստատես քո email-ը և մտնես հաշիվ։",
        button="Հաստատել email-ը", url=link("/verify-email", token),
        note=f"Հղումն աշխատում է {hours} ժամ։ Եթե դու չես գրանցվել, պարզապես անտեսիր այս նամակը։",
    )


def reset_password(to: str, name: str, token: str) -> Mail:
    minutes = settings.email_reset_minutes
    return _mail(
        to, subject=f"Գաղտնաբառի վերականգնում · {settings.app_name}",
        preheader="Նոր գաղտնաբառ սահմանելու հղումը",
        title="Գաղտնաբառի վերականգնում",
        intro=f"Բարև, {name}։ Ստացանք գաղտնաբառը փոխելու հայտ։ Սեղմիր կոճակը և ընտրիր նոր գաղտնաբառ։",
        button="Ընտրել նոր գաղտնաբառ", url=link("/reset-password", token),
        note=f"Հղումն աշխատում է {minutes} րոպե և մեկ անգամ։ Եթե դու չես խնդրել, անտեսիր նամակը. "
             "գաղտնաբառդ չի փոխվի։",
    )

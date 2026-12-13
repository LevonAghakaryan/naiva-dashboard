"""Billing emails (Armenian): receipt, reminder before a monthly charge, failed charge, cancellation,
card change. Same layout as the auth emails (templates/emails/base.html, with a details table).
A receipt and a reminder before each charge are the best defence against chargebacks."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from jinja2 import Environment, FileSystemLoader, select_autoescape

from app.integrations.email_sender import Mail
from core.config import BASE_DIR, settings

_env = Environment(loader=FileSystemLoader(BASE_DIR / "templates" / "emails"), autoescape=select_autoescape())
MONTHS = ["հունվարի", "փետրվարի", "մարտի", "ապրիլի", "մայիսի", "հունիսի", "հուլիսի", "օգոստոսի", "սեպտեմբերի",
          "հոկտեմբերի", "նոյեմբերի", "դեկտեմբերի"]


def day(dt: datetime) -> str:
    return f"{dt.day} {MONTHS[dt.month - 1]} {dt.year}"


def amd(amount: Decimal | float | int) -> str:
    return f"{int(round(float(amount))):,} ֏"


def _billing_url() -> str:
    return f"{settings.public_base_url.rstrip('/')}/billing"


def _mail(to: str, *, subject: str, preheader: str, title: str, intro: str, rows: list[tuple[str, str]],
          note: str, button: str = "Բացել «Փաթեթ» էջը") -> Mail:
    url = _billing_url()
    footer = f"{settings.company_name} · {settings.company_email}"
    html = _env.get_template("base.html").render(
        app_name=settings.app_name, subject=subject, preheader=preheader, title=title, intro=intro, rows=rows,
        button=button, url=url, note=note, footer=footer, show_link=False)
    lines = [title, "", intro, ""] + [f"{label}: {value}" for label, value in rows]
    text = "\n".join(lines + ["", f"{button}: {url}", "", note, "", f"— {settings.app_name} · {footer}"])
    return Mail(to=to, subject=subject, text=text, html=html)


def receipt(to: str, name: str, *, plan: str, amount: Decimal, card_mask: str | None, paid_at: datetime,
            period_end: datetime, renewal: bool, payment_id: int) -> Mail:
    what = "Ամսական վճարումը" if renewal else "Վճարումը"
    return _mail(
        to, subject=f"Անդորրագիր · {plan} · {amd(amount)}",
        preheader=f"{what} ստացվել է, շնորհակալություն",
        title=f"{what} ստացվել է ✓",
        intro=f"Բարև, {name}։ Շնորհակալություն։ «{plan}» փաթեթը գործում է մինչև {day(period_end)}։",
        rows=[("Փաթեթ", plan), ("Գումար", amd(amount)), ("Ամսաթիվ", day(paid_at)),
              ("Քարտ", card_mask or "—"), ("Հաջորդ գանձում", day(period_end)), ("Վճարման համար", f"#{payment_id}")],
        note="Բաժանորդագրությունը կարող ես չեղարկել կամ քարտը փոխել «Փաթեթ» էջում ցանկացած պահի։ "
             f"Հարցերի դեպքում գրիր {settings.company_email}։",
    )


def renewal_reminder(to: str, name: str, *, plan: str, amount: Decimal, charge_at: datetime,
                     card_mask: str | None) -> Mail:
    return _mail(
        to, subject=f"{day(charge_at)}-ին կգանձվի {amd(amount)} · {plan}",
        preheader="Հիշեցում ամսական վճարման մասին",
        title="Հիշեցում ամսական վճարման մասին",
        intro=f"Բարև, {name}։ {day(charge_at)}-ին «{plan}» փաթեթի համար քո քարտից ավտոմատ կգանձվի {amd(amount)}։",
        rows=[("Փաթեթ", plan), ("Գումար", amd(amount)), ("Ամսաթիվ", day(charge_at)), ("Քարտ", card_mask or "—")],
        note="Եթե չես ուզում շարունակել, չեղարկիր բաժանորդագրությունը մինչև այդ օրը «Փաթեթ» էջում. "
             "փաթեթը կգործի մինչև վճարված ժամկետի ավարտը, և գումար չի գանձվի։",
    )


def payment_failed(to: str, name: str, *, plan: str, amount: Decimal, card_mask: str | None,
                   next_retry: datetime | None) -> Mail:
    if next_retry:
        intro = (f"Բարև, {name}։ «{plan}» փաթեթի ամսական վճարումը ({amd(amount)}) չանցավ։ Փաթեթը դեռ գործում է։ "
                 f"Կրկին կփորձենք {day(next_retry)}-ին։")
        note = "Ստուգիր, որ քարտում բավարար գումար լինի, կամ փոխիր քարտը «Փաթեթ» էջում։"
        rows = [("Փաթեթ", plan), ("Գումար", amd(amount)), ("Քարտ", card_mask or "—"), ("Կրկին փորձ", day(next_retry))]
    else:
        intro = (f"Բարև, {name}։ «{plan}» փաթեթի ամսական վճարումը ({amd(amount)}) մի քանի փորձից հետո չանցավ, "
                 "ուստի փաթեթը դարձավ Free։")
        note = "Փաթեթը կարող ես նորից միացնել «Փաթեթ» էջում՝ ցանկացած քարտով։"
        rows = [("Փաթեթ", plan), ("Գումար", amd(amount)), ("Քարտ", card_mask or "—")]
    return _mail(to, subject=f"Վճարումը չանցավ · {plan}", preheader="Ամսական վճարումը չանցավ",
                 title="Ամսական վճարումը չանցավ", intro=intro, rows=rows, note=note)


def canceled(to: str, name: str, *, plan: str, until: datetime | None) -> Mail:
    if until:
        intro = f"Բարև, {name}։ «{plan}» փաթեթի բաժանորդագրությունը չեղարկված է։ Այլևս գումար չի գանձվի։"
        rows = [("Փաթեթ", plan), ("Գործում է մինչև", day(until))]
        note = "Մինչև այդ օրը կարող ես վերականգնել բաժանորդագրությունը «Փաթեթ» էջում։"
    else:
        intro = f"Բարև, {name}։ «{plan}» փաթեթի բաժանորդագրությունը չեղարկված է, և փաթեթը դարձավ Free։"
        rows = [("Փաթեթ", plan)]
        note = "Փաթեթը կարող ես նորից միացնել «Փաթեթ» էջում ցանկացած պահի։"
    return _mail(to, subject=f"Բաժանորդագրությունը չեղարկված է · {plan}", preheader="Չեղարկման հաստատում",
                 title="Բաժանորդագրությունը չեղարկված է", intro=intro, rows=rows, note=note)


def card_changed(to: str, name: str, *, card_mask: str | None, check_amount: Decimal, refunded: bool) -> Mail:
    refund_text = "վերադարձվել է նույն քարտին" if refunded else "կվերադարձվի մոտակա օրերին"
    return _mail(
        to, subject=f"Քարտը փոխված է · {settings.app_name}", preheader="Ամսական գանձումները՝ նոր քարտից",
        title="Քարտը փոխված է ✓",
        intro=f"Բարև, {name}։ Այսուհետ ամսական գանձումները կկատարվեն նոր քարտից։",
        rows=[("Նոր քարտ", card_mask or "—"), ("Ստուգման գումար", f"{amd(check_amount)}, {refund_text}")],
        note=f"Եթե քարտը դու չես փոխել, անմիջապես գրիր {settings.company_email} հասցեին։",
    )

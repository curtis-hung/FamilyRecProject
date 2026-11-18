"""Does this download look mapped wrong? (decision 2026-11-18)

Plain-language warnings shown in the import's live preview, on the import result
and in Fix mapping. They never block an import — they point at the likely
mistake so the operator can fix it before (or right after) importing. The
existing "signs look reversed" check (service.sign_check) stays as it is; these
add:

- template_mismatch — the file is a recognised issuer layout, but the mapping
  reads it differently (e.g. a Citi file read as one Amount column).
- issuer_mismatch — the card is set to one issuer, the file is another's.
- card_mismatch — none of the file's card numbers end in the card's last 4.
- payments_reversed — payments to the card come out as money out.
- empty_amount — the amount column is blank on some rows (likely a Debit/Credit file).
- description_suspect — the description column barely varies or is numbers.
- dates_future / dates_swapped — dates in the future, or posted before
  transaction date on most rows.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta

from app.ingest import templates
from app.ingest.adapters.base import FieldMapping, amount_columns

_PAYMENT = re.compile(r"\b(payment|autopay|auto pay|thank you|pymt)\b", re.IGNORECASE)
_CARD_COL = re.compile(r"card\s*(no\.?|number|#)|account\s*(#|number)", re.IGNORECASE)
_NUMERIC = re.compile(r"^[\s$()\-+.,\d]+$")


@dataclass
class Check:
    code: str
    message: str


def _style_words(mapping: FieldMapping, default_style: str) -> str:
    style, cols = amount_columns(mapping, default_style)
    if style == "debit_credit":
        return f'separate Debit ("{cols[0]}") and Credit ("{cols[1]}") columns'
    sign = "positive" if style == "positive_out" else "negative"
    return f'one column ("{cols[0]}") with money out {sign}'


def _differs(mapping: FieldMapping, want: FieldMapping, default_style: str) -> bool:
    """Whether the mapping reads the file differently from the template where it
    matters: the amount style + columns, the transaction date, and the issuer's
    main description column (extra description columns are the operator's call)."""
    try:
        mine = amount_columns(mapping, default_style)
        theirs = amount_columns(want, default_style)
    except ValueError:
        return True
    main_desc = (want.get("description") or [None])[0]
    return (
        mine != theirs
        or mapping.get("transaction_date") != want.get("transaction_date")
        or (main_desc is not None and main_desc not in (mapping.get("description") or []))
    )


def mapping_checks(
    *,
    account_kind: str,
    account_bank: str | None,
    account_last4: str | None,
    default_style: str,
    headers: list[str],
    rows: list[dict[str, str]],
    mapping: FieldMapping,
    parsed: list,  # NormalizedRow
    sign_warning: str | None,
    today: date | None = None,
) -> tuple[list[Check], templates.IssuerTemplate | None]:
    """The warnings for one file + mapping, and the recognised issuer layout (if
    any), so the UI can offer "Use the <issuer> layout"."""
    today = today or date.today()
    out: list[Check] = []
    card = account_kind == "credit_card"
    tmpl = templates.detect(headers, prefer=account_bank) if card else None

    if tmpl is not None:
        want = templates.resolve(tmpl, headers)
        if _differs(mapping, want, default_style):
            out.append(
                Check(
                    "template_mismatch",
                    f"This looks like a {tmpl.display} download. {tmpl.display} {tmpl.sign_note}; "
                    f"your mapping reads {_style_words(mapping, default_style)}. Use the "
                    f"{tmpl.display} layout unless you've checked this file is different.",
                )
            )
        bank = (account_bank or "").lower()
        if bank and bank not in ("generic", tmpl.key):
            from app.ingest.adapters import UnknownBankError, get_adapter

            try:
                bank_name = get_adapter(bank).bank_display
            except UnknownBankError:
                bank_name = account_bank
            out.append(
                Check(
                    "issuer_mismatch",
                    f"This card is set to {bank_name}, but the file looks like a {tmpl.display} "
                    "download — check you picked the right card.",
                )
            )

    # Wrong card: none of the file's card numbers end in this card's last 4.
    if card and account_last4:
        card_cols = [h for h in headers if _CARD_COL.search(h)]
        if tmpl is not None:
            card_cols += [h for h in headers if h.strip().lower() in tmpl.card_columns and h not in card_cols]
        ends = {
            re.sub(r"\D", "", r.get(c, ""))[-4:]
            for r in rows
            for c in card_cols
            if re.sub(r"\D", "", r.get(c, ""))
        }
        if ends and not any(e.endswith(account_last4) or account_last4.endswith(e) for e in ends):
            shown = ", ".join(sorted(ends)[:4])
            out.append(
                Check(
                    "card_mismatch",
                    f"The file's card numbers end in {shown}, but this card's last 4 is "
                    f"{account_last4} — is this the right card?",
                )
            )

    # Payments to a credit card should be money IN. Mostly money out → reversed.
    if card and not sign_warning:
        pays = [nr for nr in parsed if _PAYMENT.search(nr.description_raw)]
        out_pays = [nr for nr in pays if nr.amount_cents < 0]
        if pays and len(out_pays) * 2 > len(pays):
            out.append(
                Check(
                    "payments_reversed",
                    f"{len(out_pays)} of {len(pays)} payments to the card come out as money out — "
                    'the signs look reversed. Check "Amount style".',
                )
            )

    # One-column amount that's often blank → probably a Debit/Credit file.
    try:
        style, cols = amount_columns(mapping, default_style)
    except ValueError:
        style, cols = "", []
    if style in ("signed", "positive_out") and rows:
        # Any blank one is an unreadable row; this says the likely why.
        blank = sum(1 for r in rows if not r.get(cols[0], "").strip())
        if blank:
            out.append(
                Check(
                    "empty_amount",
                    f'{blank} of {len(rows)} rows have no amount in "{cols[0]}". If the file has '
                    'separate Debit and Credit columns, choose the "Two columns" amount style.',
                )
            )

    # The description column should vary from row to row and hold words.
    if len(parsed) >= 10:
        descs = [nr.description_raw.strip() for nr in parsed]
        distinct = len(set(d.lower() for d in descs))
        desc_cols = ", ".join(f'"{c}"' for c in (mapping.get("description") or []))
        if distinct <= max(2, len(descs) // 10):
            out.append(
                Check(
                    "description_suspect",
                    f"The description ({desc_cols}) has only {distinct} different value"
                    f"{'' if distinct == 1 else 's'} across {len(descs)} rows — is it the category "
                    "or status column instead of the merchant?",
                )
            )
        elif sum(1 for d in descs if _NUMERIC.match(d)) * 10 >= len(descs) * 8:
            out.append(
                Check(
                    "description_suspect",
                    f"The description ({desc_cols}) is mostly numbers — is it a card-number or "
                    "amount column instead of the merchant?",
                )
            )

    # Dates: in the future, or posted before the transaction on most rows.
    if parsed:
        future = sum(1 for nr in parsed if nr.transaction_date > today + timedelta(days=3))
        if future and future * 5 >= len(parsed):
            out.append(
                Check(
                    "dates_future",
                    f"{future} of {len(parsed)} rows are dated in the future — check the date "
                    "column (and whether the file writes day/month or month/day).",
                )
            )
        differ = [nr for nr in parsed if nr.posted_date != nr.transaction_date]
        before = sum(1 for nr in differ if nr.posted_date < nr.transaction_date)
        if len(differ) >= 3 and before * 2 > len(differ):
            out.append(
                Check(
                    "dates_swapped",
                    f"On {before} of {len(differ)} rows the posted date is before the transaction "
                    "date — the two date columns may be swapped.",
                )
            )

    return out, tmpl

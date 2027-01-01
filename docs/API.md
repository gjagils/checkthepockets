# API voor koppelingen

Eén alleen-lezen adres waarmee een andere app (zoals Maatje) kan vragen of het huishouden financieel op schema
ligt. De API geeft oordelen, percentages en, als de sleutel dat toestaat, bedragen. Geen transacties,
tegenpartijen, rekeningnummers of rekeningnamen. Er is geen adres om iets te wijzigen.

## Sleutel

Maak een sleutel bij **Instellingen › Koppelingen (API-sleutels)**. De sleutel (`ctp_…`) wordt één keer getoond;
de database bewaart alleen een SHA-256-hash en de eerste acht tekens ter herkenning. Per sleutel:

- **Bedragen meesturen** (standaard uit): zonder vinkje bevat het antwoord geen enkel bedrag in euro.
- **Intrekken**: de sleutel werkt direct niet meer. Hooguit tien sleutels per gebruiker.

Stuur de sleutel alleen in de kop, nooit in het adres:

```bash
curl -H "Authorization: Bearer ctp_…" https://<jouw-domein>/api/v1/status
```

Bewaar de sleutel aan de serverkant van de andere app (bij Maatje: als secret van de Worker), niet in een
repository en niet in logs.

## `GET /api/v1/status`

Optioneel: `?person=Gerdjan` beperkt de lijst `wealth.persons` tot die persoon (hoofdletters, spaties en
streepjes tellen niet mee). Het oordeel `overall` en het budget blijven van het hele huishouden: budgetten zijn
niet per persoon.

Antwoord met een sleutel die bedragen meestuurt:

```json
{
  "ok": true,
  "as_of": "2026-12-15",
  "generated_at": "2026-12-15T09:30:00Z",
  "overall": "on_track",
  "summary": [
    "Het vermogen ligt nu € 500 (5,3%) boven plan.",
    "De verwachting voor december ligt € 500 (5,3%) boven plan.",
    "Van het budget is 81% gebruikt op 48% van de maand; er is nog € 300 over."
  ],
  "wealth": {
    "year": 2026, "month": 12, "has_plan": true,
    "together": {
      "now":      {"status": "ahead", "plan": 9500.0, "actual": 10000.0, "difference": 500.0, "difference_pct": 5.26},
      "year_end": {"status": "ahead", "plan": 9500.0, "actual": 10000.0, "difference": 500.0, "difference_pct": 5.26}
    },
    "persons": [{"name": "Gerd-Jan", "now": {"…": "…"}, "year_end": {"…": "…"}}]
  },
  "budget": {
    "year": 2026, "month": 12, "status": "on_track",
    "budget": 1550.0, "spent": 1250.0, "expected": 50.0, "remaining": 300.0,
    "fixed": 950.0, "variable_spent": 300.0, "variable_budget": 600.0,
    "used_pct": 80.65, "variable_used_pct": 50.0, "month_progress_pct": 48.39
  },
  "data": {"last_transaction_date": "2026-12-14", "days_since_last_transaction": 1, "stale": false, "uncategorized": 1},
  "amounts_included": true
}
```

Zonder "bedragen meesturen" ontbreken `plan`, `actual`, `difference`, `budget`, `spent`, `expected`, `remaining`,
`fixed`, `variable_spent` en `variable_budget`, en staan er geen bedragen in `summary`.

### Oordelen

`status` en `overall` zijn `ahead`, `on_track`, `attention`, `behind` of `unknown`.

| Onderdeel | Vergelijking | Oordeel |
| --- | --- | --- |
| `wealth.*.now` | Vermogen bij het begin van deze maand tegenover het bevroren jaarplan (pagina Vermogensprognose). | 2% of meer boven plan: `ahead`; meer dan 2% onder: `attention`; meer dan 5% onder: `behind`; geen plan: `unknown`. |
| `wealth.*.year_end` | Prognose voor december tegenover het plan voor december. | Zelfde grenzen. |
| `budget` | Uitgegeven deze maand, met de nog verwachte terugkerende posten, tegenover het maandbudget (zelfde totalen als de budgetpagina, alle rekeningen). | Boven het budget: `behind`. Anders telt het tempo van de overige uitgaven (zonder vaste lasten): meer dan 15 procentpunt voor op de maand geeft `attention`. Geen budget: `unknown`. |
| `overall` | Het zwaarste oordeel van vermogen nu, vermogen december en budget. | `ahead` telt hier als `on_track`; `unknown` alleen als alle drie onbekend zijn. |

`data.stale` is `true` als de laatste transactie ouder is dan zeven dagen; de cijfers lopen dan mogelijk achter.
De grenzen staan bovenaan `app/financial_status.py`.

### Fouten

| Status | Antwoord | Wanneer |
| --- | --- | --- |
| 401 | `{"ok": false, "error": "invalid_key"}` | Geen, onbekende of ingetrokken sleutel, of het account is uitgeschakeld. Een ingelogde sessie telt niet. |
| 429 | `{"ok": false, "error": "rate_limited"}` | Meer dan 30 verzoeken per minuut met één sleutel, of meer dan 10 foute sleutels in 5 minuten vanaf één adres. `Retry-After` geeft de wachttijd in seconden. |

Elk antwoord heeft `Cache-Control: no-store`. Een aanroep werkt, net als de budgetpagina, de verwachte posten
van de maand bij en legt vast wanneer de sleutel voor het laatst gebruikt is; verder schrijft de API niets.

## Maatje aansluiten

Zelfde patroon als de Miso-koppeling in Maatje: een adres en een Bearer-sleutel.

1. Maak in Checkthepockets een sleutel "Maatje". Laat "bedragen meesturen" uit als Maatje alleen het oordeel
   en de zinnen toont; het weekoverzicht voor een maatje hoort geen bedragen te bevatten.
2. Zet adres en sleutel als secrets op de Maatje-Worker (`wrangler secret put`), niet in de app.
3. Laat de Worker `GET /api/v1/status?person=…` ophalen en het antwoord kort bewaren (bijvoorbeeld een uur);
   de cijfers veranderen hooguit een paar keer per dag.
4. Toon `overall` als kleur of cijfer en `summary` als tekst. Behandel 401, 429, een time-out en
   `data.stale` als "geen actuele stand", niet als "op schema".

De server van Checkthepockets moet bereikbaar zijn vanaf de Worker (publiek adres met HTTPS).

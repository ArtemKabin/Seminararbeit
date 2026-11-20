# Benchmark-Ergebnis (2026-11-20 12:20)

LLM: `lokal:qwen2.5-coder:7b` · Fragen: 15 · Datenbank: 13 Tabellen

| Modus | EX | Ø SQL-Versuche | Ø LLM-Aufrufe | Ø Tokens | Ø Latenz (ms) |
|---|---|---|---|---|---|
| Naiver Einzelprompt | 0% (0/15) | 1.00 | 1.0 | 594 | 3,469 |
| Agenten-Pipeline | 73% (11/15) | 1.00 | 3.0 | 2,876 | 12,885 |

## Einzelergebnisse

| ID | Frage | naive | agent |
|---|---|---|---|
| q01 | Wie hoch war der Umsatz pro Region im letzten Quartal? | ❌ | ✅ (1 Vers.) |
| q02 | Wie hat sich der Umsatz 2026 pro Monat entwickelt? | ❌ | ✅ (1 Vers.) |
| q03 | Welche Produktkategorie hat die höchste Marge? | ❌ | ✅ (1 Vers.) |
| q04 | Zeige die Top 5 Kunden nach Umsatz. | ❌ | ❌ (1 Vers.) |
| q05 | Wie hoch ist die Retourenquote pro Vertriebskanal? | ❌ | ❌ (1 Vers.) |
| q06 | Durchschnittlicher Warenkorb B2B vs. B2C in 2026 | ❌ | ✅ (1 Vers.) |
| q07 | Wie viele Kunden haben pro Jahr bestellt? | ❌ | ❌ (1 Vers.) |
| q08 | Wie hoch waren die Erstattungen 2026 nach Grund? | ❌ | ❌ (1 Vers.) |
| q09 | Wie viele offene Support-Tickets mit hoher Priorität gibt es je Anliegen? | ❌ | ✅ (1 Vers.) |
| q10 | Wie hoch war der Umsatz je Produktkategorie im Jahr 2026? | ❌ | ✅ (1 Vers.) |
| q11 | Wie viele Bestellungen gab es 2025 pro Vertriebskanal? | ❌ | ✅ (1 Vers.) |
| q12 | Welches Produkt wurde 2026 am häufigsten verkauft (Stückzahl)? | ❌ | ✅ (1 Vers.) |
| q13 | Wie viel Rabatt wurde 2025 insgesamt gewährt? | ❌ | ✅ (1 Vers.) |
| q14 | Wie hoch ist der aktuelle Lagerbestand in Stück je Lager? | ❌ | ✅ (1 Vers.) |
| q15 | Wie hoch war die Marge mit Geschäftskunden in der Region Süd im Jahr 2026? | ❌ | ✅ (1 Vers.) |

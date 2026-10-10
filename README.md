# Unified ratings history

Moody's, S&P and Fitch publish their rating histories as ZIPs of thousands of small XML files. This tool turns the ZIPs **you download yourself** into clean tables, with the same bond matched across agencies.

It contains no ratings data and downloads nothing. Everything runs on your computer.

## Before you use it: CUSIPs

Bonds are matched on CUSIP, the only bond identifier the three agencies share. CUSIP data is licensed. The notice on Fitch's download says that using it for anything other than clearing and settlement needs a licence from the CUSIP Service Bureau, and restricts publishing or distributing it.

The output includes CUSIPs so that you can join it to your own data. It is meant for use on your own computer: do not publish or share the downloaded files or the output. Local use may still need a licence, so read each agency's terms and check.

## 1. Download the files

US rules (SEC Rule 17g-7(b)) require each agency to publish its rating history for free. Open each page in your browser and download the ZIPs yourself. You may be asked to register, sign in or accept terms first.

| Agency | Download page |
|---|---|
| Moody's | [ratings.moodys.com/sec-17g-7b](https://ratings.moodys.com/sec-17g-7b) |
| S&P | [spglobal.com/ratings/en/regulatory/ratingshistory](https://www.spglobal.com/ratings/en/regulatory/ratingshistory) |
| Fitch | [fitchratings.com/ratings-history-disclosure](https://www.fitchratings.com/ratings-history-disclosure) |

**Moody's**

1. Sign in, or create an account.
2. Read the notice. By downloading, you agree to Moody's giving your name, email address and company to CUSIP Global Services.
3. Download **100% XBRL ratings history - Issuer file** (`xbrl100-issuer-DATE.zip`). You do not need the Obligor file, which holds company ratings.

**S&P**

1. Sign in if asked, and find the **100% Disclosures** list.
2. Download every category in that list. Each is its own ZIP:

   | On the page | File |
   |---|---|
   | Financial Institutions | `SP-Financial-DATE.zip` |
   | Insurance Companies | `SP-Insurance-DATE.zip` |
   | Corporate Issuers | `SP-Corporate-DATE.zip` |
   | US Public Finance | `SP-US-Public-DATE.zip` |
   | International Public Finance | `SP-INT-Public-DATE.zip` |
   | Sovereign | `SP-Sovereign-DATE.zip` |
   | Residential Mortgage Backed Securities | `SP-RMBS-DATE.zip` |
   | Commercial Mortgage Backed Securities | `SP-CMBS-DATE.zip` |
   | Collateralized Loan Obligations | `SP-CLO-DATE.zip` |
   | Collateralized Debt Obligations | `SP-CDO-DATE.zip` |
   | Asset Backed Commercial Paper | `SP-ABCP-DATE.zip` |
   | Other Asset Backed Securities | `SP-Other-ABS-DATE.zip` |
   | Other Structured Finance Products | `SP-Other-SFP-DATE.zip` |

3. Skip the **National Scale Ratings** lists further down.

**Fitch**

1. Read the CUSIP notice and choose whether to accept it.
2. Download the ratings history ZIP (`Fitch_Ratings-DATE.zip`).

Then put the ZIPs in `data/raw/`. Do not unzip them. Subfolders are optional:

```
data/raw/
  moodys/   xbrl100-issuer-DATE.zip
  snp/      SP-Corporate-DATE.zip, SP-US-Public-DATE.zip, ...
  fitch/    Fitch_Ratings-DATE.zip
```

Keep only one edition of each file, and use files from the same month where you can. A missing file just means fewer matches.

## 2. Run it

You need [uv](https://docs.astral.sh/uv/).

```bash
uv run ratings check
```

```bash
uv run ratings build
```

Tables are written to `data/output/` as Parquet and CSV. Add `--no-csv` to skip the large CSV files, or `--workers 2` to use less memory.

The full `rating_actions.csv` is far too big for Excel. Export a smaller piece instead:

```bash
uv run ratings export --issuer "example corp" --from 2020-01-01 --matched-only --file data/output/example.csv
```

## What you get

**`bonds`**: one row per bond, with CUSIP, issuer, name, sector, coupon, maturity, par value and which agencies rate it.

**`rating_actions`**: one row per rating action. Join it to `bonds` on `bond_id` to get the CUSIP. `rating_published` is exactly what the agency published. The other rating columns are derived:

- `rating`: without markers such as `(sf)`.
- `rating_rank`: a number from 1 (best) to 22 (default). Only global long-term ratings have one. See [the rating scale](#the-rating-scale).
- `in_or_near_default`: true for rank 20 and below, blank if there is no rank.
- `rating_scale`: `global`, `short_term`, `national`, `preliminary`, `special`, `withdrawn` or `unrecognised`.
- `enhancement`: `enhanced` if the rating relies on insurance or a guarantee, `underlying` if it does not, blank if the agency does not say.

**`ratings_compare`**: one row per bond rated by two or more agencies, with each agency's latest published long-term rating and the gap in notches. Enhanced ratings are left out. The status is `rated`, `withdrawn`, `unranked` or `ambiguous`; ambiguous means the published ratings conflict, so none is chosen.

**Check `same_basis` before using `notch_gap`.** It is false when one agency's rating is marked as underlying and another's does not say. Many insured municipal bonds show a large gap for that reason alone: one rating reflects the borrower and the other appears to reflect the insurer. The `_basis` columns show which is which.

In this table, `in_or_near_default` is true when every agency with a ranked rating has the bond at rank 20 or below. Ignore `notch_gap` for these bonds, because the agencies label default differently.

**`run_report.json`**: what was read, skipped, matched and not recognised.

Action codes come from the SEC schema: `HS` already in place when the history starts, `NW` new, `UP` upgrade, `DG` downgrade, and withdrawn because of default (`WD`), because the debt was paid off (`WE`) or for another reason (`WO`). They are blank where the agency left them blank, which S&P often does, for example on affirmations.

## The rating scale

| Rank | Moody's | S&P | Fitch |
|---|---|---|---|
| 1 | Aaa | AAA | AAA |
| 2, 3, 4 | Aa1, Aa2, Aa3 | AA+, AA, AA- | AA+, AA, AA- |
| 5, 6, 7 | A1, A2, A3 | A+, A, A- | A+, A, A- |
| 8, 9, 10 | Baa1, Baa2, Baa3 | BBB+, BBB, BBB- | BBB+, BBB, BBB- |
| 11, 12, 13 | Ba1, Ba2, Ba3 | BB+, BB, BB- | BB+, BB, BB- |
| 14, 15, 16 | B1, B2, B3 | B+, B, B- | B+, B, B- |
| 17, 18, 19 | Caa1, Caa2, Caa3 | CCC+, CCC, CCC- | CCC+, CCC, CCC- |
| 20 | Ca | CC | CC |
| 21 | C | C | C |
| 22 | (none) | D, SD | D, RD |

The numbers are this tool's own convention. The agencies publish letters only, and other sources number them differently, mostly at the bottom. [One NYU Stern study](https://www.stern.nyu.edu/sites/default/files/assets/documents/con_041250.pdf), for example, counts from 0 to 20 and puts Moody's C level with S&P's D.

**Rank 22 does not catch every default:**

- Moody's has no D. Its C is "typically in default", and Ca is "likely in, or very near" it.
- S&P rates a defaulted bond D. SD is defined for issuers, though a few bonds carry it too.
- Fitch uses RD and D for issuers. A defaulted corporate bond is usually rated from CCC down to C, depending on expected recovery, so `in_or_near_default` can miss some.

## Limits

- **Not current ratings.** Agencies may publish actions up to 12 months late (24 months in some cases). "Latest" means latest published.
- History generally covers ratings outstanding on or after 15 June 2012.
- Bonds without a CUSIP are kept but never matched. Names are not used to guess.
- `bond_id` can change from one build to the next. Do not store it as a permanent ID; use `cusip` to join to other data.
- `par_value` is as published. Moody's figures appear to be in millions.
- `coupon` is a fraction: 0.05 means 5%.

## Development

```bash
uv run pytest
```

Tests use invented data only. Never commit downloaded files or output; `.gitignore` covers both.

## Licence

The code is under the [MIT licence](LICENSE). That covers the code only, not the agencies' ratings data or CUSIPs, which have their own terms.

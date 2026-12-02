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

For ratings at every month end, for example to join to monthly bond returns:

```bash
uv run ratings monthly --sector Corporate
```

This writes `ratings_monthly.parquet` into the build's folder, `data/output/` unless you give `--from-build`. Narrow it with `--issuer`, `--sector`, `--cusip`, `--from` and `--to`, and end the `--file` name in `.csv` for CSV. Without a filter it covers every bond, which is a very large table. Run it again after each new build.

## 3. Ask questions

These read the last build and take a few seconds at most. They print the first rows; add `--limit 200` to print more, or `--file answer.csv` (or `.parquet`) to save everything.

| Command | What it shows |
|---|---|
| `uv run ratings show 123456AB7` | One bond's full history from all three agencies |
| `uv run ratings issuer "example corp"` | A company's bonds with their latest ratings, rated ones first, including bonds under its other names |
| `uv run ratings lookup my_cusips.csv --date 2020-06-30` | Ratings for your own list of CUSIPs on a date, or the latest without `--date` |
| `uv run ratings changes --from 2024-01-01 --to 2024-12-31` | Upgrades and downgrades. `--crossed` keeps only moves between `IG` and `HY` |
| `uv run ratings splits --sector Corporate` | Bonds the agencies disagree on most |
| `uv run ratings stats --sector Corporate` | Where ratings stood a year later, in percent, for each agency. `--by company` counts each company once |
| `uv run ratings first --sector Corporate` | Which agency moved first when two made the same kind of change, and by how many days |
| `uv run ratings outlooks` | How often a new outlook or watch led to an upgrade or downgrade within a year |
| `uv run ratings diff path/to/older/build` | What changed since an older build |
| `uv run ratings doctor` | Missing or mismatched ZIPs, and odd data in the build |

`changes`, `splits`, `stats`, `first` and `outlooks` all take `--sector`; all but `stats` also take `--issuer`.

- **`lookup`** needs a column called `cusip`, with commas between columns, or one CUSIP per line. With `--date`, bonds that had matured by then have no ratings. If the list has been through Excel, check that it kept leading zeros and did not turn CUSIPs like `12345E108` into numbers.
- **`changes`** counts only moves straight from one long-term rating to another, for each agency separately. It leaves out moves across a withdrawal or a spell of conflicting ratings. The last 12 months may be incomplete.
- **`splits`** leaves out bonds where `same_basis` is false, that every agency puts in or near default, or that have matured.
- **`stats`** compares each year end with the next, from 2013 to the last complete year. Files miss many bonds that were gone before June 2012, so earlier years would be misleading. It counts bonds, not companies, so it will not match the agencies' own published studies. `NR` means withdrawn, matured or no longer ranked. With `--by company`, a company's bonds with the same rating share one vote.
- **`first`** pairs moves in the same direction, on the same bond, within 180 days of each other (`--within` changes that). A company's bonds moving on the same dates count once. It leaves out the last 12 months, which may be incomplete, unless `--to` reaches into them. Moving first does not show that one agency caused the other to follow.
- **`outlooks`** covers S&P only, because the Moody's and Fitch files contain no outlooks or watches. S&P gives outlooks mainly for US public finance bonds; few corporate bonds carry one.
- **`diff`** needs the older tables, and each build replaces the last. Keep a copy, or build into a new folder with `--out` and pass it with `--from-build`. Bonds without a CUSIP are matched on the agency's own ID or, failing that, their details, so a corrected name can show up as one bond removed and one added. For bonds with a CUSIP, it also reports a changed issuer, name, sector, coupon or maturity.
- **`doctor`** only reports. It never changes the data.

## What you get

**`bonds`**: one row per bond, with CUSIP, issuer, name, sector, coupon, maturity, par value and which agencies rate it. It also has one [overall rating](#the-overall-rating), based on the latest published ratings.

**`rating_actions`**: one row per rating action. Join it to `bonds` on `bond_id` to get the CUSIP. `rating_published` is exactly what the agency published. The other rating columns are derived:

- `rating`: without markers such as `(sf)`.
- `rating_rank`: a number from 1 (best) to 22 (default). Only global long-term ratings have one. See [the rating scale](#the-rating-scale).
- `in_or_near_default`: true for rank 20 and below, blank if there is no rank.
- `rating_scale`: `global`, `short_term`, `national`, `preliminary`, `special`, `withdrawn` or `unrecognised`.
- `enhancement`: `enhanced` if the rating relies on insurance or a guarantee, `underlying` if it does not, blank if the agency does not say.

**`rating_periods`**: one row per bond, agency and period with the same long-term rating, following the same rules as `ratings_compare` below. A period includes `valid_from` but not `valid_to`, which is blank for the latest one. To get ratings on a date:

```sql
SELECT * FROM 'data/output/rating_periods.parquet'
WHERE valid_from <= DATE '2020-06-30' AND (valid_to IS NULL OR valid_to > DATE '2020-06-30')
```

If an agency ever marks a bond's rating as underlying, only its underlying ratings are used, for the whole history.

**`ratings_compare`**: one row per bond rated by two or more agencies, with each agency's latest published long-term rating and the gap in notches. Enhanced ratings are left out. The status is `rated`, `withdrawn`, `unranked` or `ambiguous`; ambiguous means the published ratings conflict, so none is chosen.

**Check `same_basis` before using `notch_gap`.** It is false when one agency's rating is marked as underlying and another's does not say. Many insured municipal bonds show a large gap for that reason alone: one rating reflects the borrower and the other appears to reflect the insurer. The `_basis` columns show which is which.

In this table, `in_or_near_default` is true when every agency with a ranked rating has the bond at rank 20 or below. Ignore `notch_gap` for these bonds, because the agencies label default differently.

**`ratings_monthly`** (from `ratings monthly`): one row per bond and month end, with each agency's rating side by side and the overall rating. A rating is blank if the agency had none, had withdrawn it, or its ratings conflicted. Months with no rating at all are left out, as are months from maturity onwards. The table stops 12 months before the date of the oldest ZIP, because agencies may publish that late.

**`run_report.json`**: what was read, skipped, matched and not recognised.

Action codes come from the SEC schema: `HS` already in place when the history starts, `NW` new, `UP` upgrade, `DG` downgrade, and withdrawn because of default (`WD`), because the debt was paid off (`WE`) or for another reason (`WO`). They are blank where the agency left them blank, which S&P often does, for example on affirmations.

## Companies

The agencies often spell the same issuer differently, and issuers change names. In `bonds`, `company_id` groups them, `company` is the most common name, and `company_basis` says how the bond was linked:

- `lei`: the agency gave the issuer's Legal Entity Identifier, which becomes the `company_id`.
- `cusip`: other bonds with the same first six CUSIP characters point to one company.
- `name`: the names match after ignoring punctuation, capitals, accents and spellings such as Corp. and Corporation. Acme Inc. and Acme LLC stay separate.

LEIs and CUSIP prefixes are used only for corporate, financial, insurance, sovereign and international public issuers. Elsewhere, they can stand for a conduit, trustee or sponsor behind many unrelated deals, so those bonds are grouped by name alone. A clue that points to more than one company is not used.

This groups issuers, not corporate families: a parent and its subsidiaries are usually separate companies. It can still miss links or, rarely, join two companies with the same name.

## The overall rating

`overall_rank` is the middle of three ratings, the lower of two, or the only one. `worst_rank` is the lowest of them. `grade` is `IG` (investment grade) when `overall_rank` is 10 or better, otherwise `HY` (high yield). Ratings without a rank are ignored.

This is a common convention, not an agency rating. When `same_basis` is false, the overall rating mixes different kinds of rating, so treat it with care.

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

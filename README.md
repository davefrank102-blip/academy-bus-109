# Exit 109

Phone timetable for Academy Bus at **Garden State Parkway Exit 109** (Lincroft / Red Bank park and ride) on the Parkway to Port Authority route.

Live site, once Pages is turned on: <https://davefrank102-blip.github.io/academy-bus-109/>

The timetable is already on `main`. GitHub’s token for this repo cannot create the Pages site (the API returns 403). Turn it on once:

1. Open [Settings → Pages](https://github.com/davefrank102-blip/academy-bus-109/settings/pages).
2. Under **Build and deployment**, choose **Deploy from a branch**.
3. Branch **main**, folder **/ (root)**, then Save.

The URL above should load about a minute later.

It shows the next buses from Exit 109 into the city and the next buses back from Port Authority, using America/New_York. Monday–Thursday, Friday, and the posted holiday sheets are separate. Weekend days have no sheet. After the first visit it works offline, and you can add it to your home screen.

## Where the times come from

Academy only publishes this route as a PDF on the [commuter schedules page](https://academybus.com/commuter). The PDF has real text (it is an Excel export), so the refresh job reads stop columns by position. Exit 109 is fare zone 29. Bold times are PM, which is what the sheet says.

The Monday–Thursday file currently on the site is `ParkwaytoPort_Oct8_2026.pdf` and is printed **9/1/2026**. Friday is a different file. Holiday schedules A, B, and C cover the days named on those PDFs. A sheet dated January 4, 2027 is already linked and is used from that morning on.

Express buses that do not stop at Exit 109 are left out. `scripts/test_schedule.py` checks the parsed Exit 109 times against the fare-zone 29 column in each saved PDF, plus a handful of times read off the Monday–Thursday sheet.

## Refresh

GitHub Actions runs [`.github/workflows/refresh-schedule.yml`](.github/workflows/refresh-schedule.yml) every day at 11:30 UTC, and you can run it by hand:

1. Open the **Actions** tab in this repo.
2. Choose **Refresh schedule**.
3. Click **Run workflow**.

The job opens the commuter page and uses the PDF links it finds for Parkway to Port Authority (not Wall Street). It does not assume the file name. If that page has no matching link, it tries the last known Parkway to Port URL.

When a PDF validates (times parse, Exit 109 is present, trips are sorted, there are enough of them), the job commits `data/schedule.json` and GitHub Pages picks it up. If extraction fails, it does **not** replace the last good times. It opens a GitHub issue and the site shows a banner with a link to the new PDF.

On the phone, **Check for updates** reloads `data/schedule.json` and bypasses the service-worker cache.

## Notes that are easy to miss

- The Monday–Thursday PDF prints **CL** on one return trip and does not define it. The Friday and holiday sheets in the same set define CL as Coastliner.
- Jon Bon Jovi Service Area is marked with an asterisk. Sheets that include a legend say it was previously Cheesequake. Arrive Port Authority is also starred, and that legend does not explain that star separately.
- One Jon Bon Jovi time on the Monday–Thursday sheet is highlighted yellow. Gate-change rows use the same yellow, and the PDF does not say what the other highlight means.
- Academy’s December 14, 2026 notice says no service on Christmas Day (December 25) and “New Year’s Day 12/31”. Schedule C is the New Year’s Eve timetable and lists trips on December 31. This app follows Schedule C that day and treats January 1, 2027 as no service.

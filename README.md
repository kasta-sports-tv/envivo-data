# envivo-data

Sports Match Center data collector.

## Automatic updates

- GitHub Actions updates `matches.json` every 2 hours.
- You can also start an update manually from the **Actions** tab:
  1. Open **Update sports data**.
  2. Press **Run workflow**.
  3. Confirm **Run workflow**.

## Output

The generated `matches.json` contains matched stream links, match metadata, team logos and available event posters. Stream entries are marked with `"streamType": "kwp1"`.

The scheduled workflow uses UTC and runs at minute 0 of every second hour. GitHub may delay scheduled runs slightly.

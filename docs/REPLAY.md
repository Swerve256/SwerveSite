# The Swerve Replay
The homepage and Replay library share one curated file, `data/replay.json`. No OBS, Streamer.bot, login, database, or publishing job changes are needed.

- Move the previous featured episode into the `episodes` list and set the new `featured` entry. Use the horizontal upload's public YouTube video ID when both versions exist, and keep the recap free of plot outcomes.
- Add Shorts under `clips` with the public Short's ID, title, series, and a category of `first-try`, `chaos`, or `challenges`. Set `spoiler` to true if a title or thumbnail reveals an outcome. The homepage and default Replay view will omit those clips.
- Set `sourceId` only if the source VOD is confirmed. It adds a Full stream link below the clip.
- Check both pages on desktop and mobile before publishing. Serve the repository through HTTP, such as `python -m http.server 8000`, so the existing JSON requests work. Check the default and toggled spoiler states, search, and actual clip destinations on YouTube.
- Community stats still update through the existing validated stream workflow. The homepage displays the snapshot timestamp in Central Time.

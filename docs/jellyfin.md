# Connecting Jellyfin

The program works without this step: Jellyfin finds NFO files and pictures next to the videos by itself. With a connection it also rescans after the work, updates covers and lets you choose a library from a list.

## API key

1. In Jellyfin open **Dashboard > API Keys** and press **+**. Give the key any name.
2. In the admin page open **Jellyfin**, enter the address (`http://127.0.0.1:8096`) and the key.
3. Press **Check the connection**, then **Save**.

If the program runs in Docker, 127.0.0.1 is the container itself. Use `http://host.docker.internal:8096` or the address of the server in your network.

## Type of the library

For series create a library of the type **Shows**. In a library of the type **Movies** Jellyfin shows every episode as a separate film, without the series, the season and the number.

## Several servers

Press **Add a server** and give each one a name. Every server has its own key, its own libraries and its own check box for the rescan. When the queue is finished, the servers are updated one after another. A server that is switched off is shown as an error, the others still get the new data. If a server does not have the described videos, it only rescans its libraries.

**Remove from the list** forgets the address and the key here. Nothing changes in Jellyfin itself.

In the settings file each server is a section:

```toml
[[jellyfin]]
name = "Living room"
url = "http://192.168.1.20:8096"
api_key = "..."
rescan_after = true
```

One server can also come from `JELLYFIN_URL` and `JELLYFIN_API_KEY`. It is shown on the page, but is changed only in the environment.

## Choosing a library

The list shows the libraries of your server. If Jellyfin runs in Docker or on another computer, it sees the folder under its own path. Enter the path that is right for this program. It needs permission to write there: NFO files and pictures lie next to the videos, a key alone is not enough.

| Your video | Type of the Jellyfin library |
|---|---|
| Series with episode numbers | Shows |
| Everything else | Movies, or Home Videos and Photos |

In a "Home Videos and Photos" library Jellyfin shows less information. Choose "Movies" to see plots, tags and collections.

## Your data before data from the internet

Jellyfin may find a wrong film for a home video and take its title and poster. The button **Put my data first** changes the settings of one library:

- NFO files become the first source of titles and descriptions;
- Jellyfin no longer writes its own data over the NFO files;
- with the check box: TheMovieDb and other internet sources are turned off for this library.

First you see the list of changes, nothing is changed yet. **Undo** puts back the settings from before the first change. Other libraries stay as they are.

## Series

```
Shows/
  Garden Diary/
    tvshow.nfo            written by the program
    poster.jpg
    Season 1/
      season.nfo
      Garden Diary S01E01.mkv
      Garden Diary S01E01.nfo
      Garden Diary S01E01-thumb.jpg
```

The program understands `S01E02`, `1x02` and double episodes. The model also gets the plot of the previous episode, so names and events stay connected. That is why it is better to process a series in order, as the program does itself.

After the work the program writes the new texts of the episodes, the season and the series through the API and asks Jellyfin to look for new pictures. It never uses "Replace all metadata": in our tests that emptied items instead of reading the NFO again. Episodes without a description keep their numbers and data. One limit: when a season is described again, Jellyfin adds the new tags to the old ones.

The program finds a video on the server by its path inside the library: `Trips/Season 1/S01E01.mkv` must be the same on both sides. For a file or a series directly in the folder of the library, the name of that folder must be the same too. Without a certain match the item on the server is left alone, and Jellyfin only reads the NFO file during its scan.

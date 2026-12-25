# Films

A FILMS entry on the arc that lists the films most recently released on a
streaming service, with posters, newest first.

```
TMDB ──▶ beo-source-films (port 8786) ──▶ softarc/films.html
```

**Starting a film on a TV is not built yet.** The list can be browsed and each
film opened for its description. GO on a film says so on screen and does
nothing else.

## Why TMDB

Netflix and the other services publish no catalogue. TMDB does know which
films are on which service in which country, and has an API that is free for
personal use. So the list is TMDB's view of a service's catalogue, not the
service's own, which matters in two ways:

* It cannot show anything personal: no "My List", no "Continue watching".
* It can be wrong about a single film. A title is sometimes listed under a
  service before it can be watched there. Films with a release date in the
  future are left out for that reason, which removes most of them.

## Setting it up

1. Get a TMDB API key: an account at themoviedb.org, then Settings, API. The
   key is for personal use, one per owner, so none is shipped with the project.
2. Put it in `/etc/beosound5c/secrets.env`:

   ```
   TMDB_API_KEY=...
   ```
3. Add the source to `menu` in `/etc/beosound5c/config.json`, and say which
   country's catalogue to show:

   ```json
   "menu": { "...": "...", "FILMS": "films" },
   "films": { "provider": "netflix", "region": "SE" }
   ```
4. A fresh install has the unit already. A device that was set up before
   this source existed does not, and an update will not add it: updates
   refresh the unit files that are installed and never install a new one.
   Stamp it in by hand, as the user the services run as:

   ```bash
   cd ~/beosound5c
   sed -e "s|__USER__|$(id -un)|g" -e "s|__HOME__|$HOME|g" -e "s|__UID__|$(id -u)|g" \
       services/system/beo-source-films.service \
       | sudo tee /etc/systemd/system/beo-source-films.service >/dev/null
   sudo systemctl daemon-reload
   sudo systemctl enable --now beo-source-films
   sudo systemctl restart beo-router beo-ui    # the menu is read at start
   ```

| Setting | Default | |
| --- | --- | --- |
| `provider` | `netflix` | `netflix`, `prime`, `disney`, `hbo`, `apple`, `skyshowtime`, `viaplay`, `svt`, `tv4`, or a TMDB provider id |
| `region` | `SE` | Two-letter country code. Catalogues differ per country; use the one the films will be watched in |
| `language` | `en-US` | Titles and descriptions |
| `count` | `60` | How many films to list |
| `min_votes` | `0` | Hide films with fewer TMDB votes. A film released this week has few votes however good it is, so the default hides nothing |

Without a key the service logs that and exits, like the news source without
its key.

## On the arc

One flat list. The wheel moves through it, LEFT opens the selected film's
page (release date, rating, description), RIGHT goes back.

Posters are shown whole. The arc crops images to a square, which suits album
covers and cuts the title off a poster, so the films view turns that off, and
with it the "stack of cards" drawn behind items that can be opened, which is
square as well.

The list is refreshed every six hours.

## Attribution

This product uses the TMDB API but is not endorsed or certified by TMDB. The
view says where its data comes from, and each film's page carries the full
notice, as TMDB's terms require.

# Netlify-only upload (dashboard + results viewer)
Upload the CONTENTS of this folder to a new GitHub repo (drag-and-drop works: it is well under 100 files), then import the repo in Netlify.
No settings needed: `netlify.toml` runs `netlify/build.sh`. Results come from the single file `netlify/results_bundle.json`.
For the LIVE dashboard, add the Netlify environment variable `VITE_API_BASE` = your backend URL, then redeploy (see the main README, "Going live").

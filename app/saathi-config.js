/* Deployment settings, written by deploy/deploy.sh.
   gateway:  Cloud Run URL of the Saathi gateway ("" = same origin, as with `python -m pidfactory serve`).
             Firebase Hosting rewrites /api/** to Cloud Run, but WebSockets must go to Cloud Run directly.
   firebase: Identity Platform web config ({apiKey, authDomain, projectId}); null = local demo identity. */
window.SAATHI = { gateway: "", firebase: null };

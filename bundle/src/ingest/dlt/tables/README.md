# tables/

`make bundle-deploy CLIENT=<client>` checks `clients/<client>/ingestion.yaml` and
copies it here as `ingestion.yaml` (git-ignored), so the bundle uploads it and the
`nova-ingest` job can read it. Edit the file in `clients/<client>/`, never here.

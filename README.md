# Weather Outlook

Weather Outlook shows current conditions and a seven-day forecast for a city, street address, or coordinate pair. The browser supports Brazilian Portuguese, English, and Spanish. A local Python and SQLite index resolves locations, and Open-Meteo supplies weather in metric units using the America/Sao_Paulo time zone.

## Run locally

Use Python 3.14.

```sh
python3.14 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/weather-outlook
```

Open <http://localhost:8081>. API documentation is available at <http://localhost:8081/swagger-ui/index.html>. To call a protected endpoint in Swagger, execute `POST /api/tokens` and paste the token for that endpoint into **Authorize**. Tokens last five minutes.

### Application settings

| Environment variable | Default |
| --- | --- |
| `MICRONAUT_SERVER_HOST` | `localhost` locally, `0.0.0.0` in the image |
| `MICRONAUT_SERVER_PORT` | `8081` locally, `8080` in the image |
| `WEATHER_JWT_SECRET` | Random key at startup when empty |
| `GEOCODER_DB` | `.geocoder/brazil.sqlite` locally, `/geocoder/brazil.sqlite` in Compose |
| `NATIONAL_WEATHER_URL` | `https://api.weather.gov` |
| `OPEN_METEO_URL` | `https://api.open-meteo.com` |
| `GRAFANA_URL` | `http://localhost:3000` |
| `INFLUX_URL` | `http://localhost:8086` |
| `INFLUX_ORG` | `weather` |
| `INFLUX_BUCKET` | `forecasts` |
| `INFLUX_WRITE_TOKEN` | Empty, which disables writes |

The application uses Python's async HTTP client. The `MICRONAUT_*` environment variable names and image repository preserve the specification's deployment interface. The National Weather Service URL is reserved for a future integration. Open-Meteo is the active forecast provider.

Generate a shared JWT key with `openssl rand -base64 32`. Set the same value on all replicas to preserve token validity across replicas and restarts.

City and address searches use a locally generated index. Coordinate forecasts are available without an index.

## Build and run the Docker image

From the repository root, build the application image and run it on loopback.

```sh
docker build --tag weather-app:local .
docker run --rm --name weather-app \
  --publish 127.0.0.1:8080:8080 \
  --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges \
  weather-app:local
```

Open <http://localhost:8080> or check <http://localhost:8080/api/health>. The standalone container uses Open-Meteo for weather and disables InfluxDB writes by default. To enable searches, mount the index with `--mount type=bind,src="$PWD/.geocoder",dst=/geocoder,readonly` and pass `-e GEOCODER_DB=/geocoder/brazil.sqlite` to `docker run`.

## Run with Docker Compose

Set `INFLUX_ADMIN_PASSWORD`, `INFLUX_ADMIN_TOKEN`, and `GRAFANA_ADMIN_PASSWORD` in your local `.env` file. InfluxDB requires a bootstrap password of at least eight characters. Compose uses the bootstrap token for writes and Grafana queries unless you supply scoped `INFLUX_WRITE_TOKEN` and `INFLUX_READ_TOKEN` values. Provision scoped tokens against the initialized bucket before configuring the services to use them.

```sh
docker compose up --build -d --wait
```

The application listens on <http://localhost:8080> and Grafana on <http://localhost:3000>. Sign in to Grafana as `admin` with the configured password. The forecast links to Grafana after a successful InfluxDB write. InfluxDB is accessible on the Compose network and stores forecast records for 90 days.

### Build the address index

Download an OpenStreetMap place export for the region you need. The importer accepts GraphHopper's JSONL place export format. The Brazil extract supplies the address data for this workspace. [Brazil OpenStreetMap export](https://download1.graphhopper.com/public/south-america/brazil/index.html)

```sh
.venv/bin/python -m app.geocoder_import .geocoder/brazil.sqlite \
  --source photon-dump-brazil-1.0-latest.jsonl.zst
```

The importer writes a SQLite database. Keep the archive if you want to rebuild the index. Compose mounts `.geocoder/` read-only. Set `GEOCODER_DATA_DIR` and `GEOCODER_DB_NAME` in `.env` to use a different directory or filename. Autocomplete and reverse lookup cover the imported data. [OpenStreetMap data and license](https://www.openstreetmap.org/copyright)

## Deploy to Kubernetes

Provision InfluxDB 2.x with an organization, a bucket and its retention policy, and scoped read and write tokens. Create the namespace and the `weather-secrets` Secret. For example, create the Secret from a local file containing `INFLUX_WRITE_TOKEN`, `INFLUX_READ_TOKEN`, `GRAFANA_ADMIN_PASSWORD`, and a shared `WEATHER_JWT_SECRET` as `KEY=value` entries.

```sh
kubectl create namespace weather
kubectl -n weather create secret generic weather-secrets --from-env-file=/path/to/weather-secrets.env
```

Set `INFLUX_URL`, `GRAFANA_URL`, and any custom organization or bucket in `deploy/kubernetes/kustomization.yml`. Set the `weather-app` image mapping to your published image. The Grafana URL must be reachable from browsers. To enable geocoding, mount a volume containing the SQLite index read-only at `/geocoder` in the app Deployment. Both replicas need access to the index. The configured path is `/geocoder/brazil.sqlite`. Expose the application and Grafana Services through your cluster's ingress or other routing configuration.

```sh
kubectl apply -k deploy/kubernetes
kubectl -n weather rollout status deployment/weather-app
kubectl -n weather rollout status deployment/grafana
```

## Verify and publish

```sh
.venv/bin/python -m unittest discover -s tests -v
node --check app/static/weather.js
node --check app/static/translations.js
kubectl kustomize deploy/kubernetes
```

On pushes to `main`, the GitHub Actions workflow verifies the application, renders the manifests, checks the running Compose stack, and scans the image with Trivy. It publishes the verified image to Docker Hub using the version in `pyproject.toml`.

Set `DOCKERHUB_USERNAME` to your Docker ID in GitHub's Actions repository variables. An existing secret with the same name also works. Set `DOCKERHUB_TOKEN` as an Actions repository secret containing a Docker Hub personal access token with write access to `pysystecnologia/weather-micronaut-app`. A token stored under the legacy secret name `DOCKERHUB_PASSWORD` also works. [Docker Hub access tokens](https://docs.docker.com/security/access-tokens/)

To enable deployment to an existing Kubernetes installation, set the repository variable `DEPLOY_TO_KUBERNETES` to `true` and configure `KUBE_CONFIG_B64` in the `production` environment. The workflow deploys the image by digest and waits for the app rollout.

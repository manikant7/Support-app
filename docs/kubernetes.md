# Kubernetes

The Helm chart in `deploy/helm/support-app` runs the web, API and worker deployments and migrates the
database before each upgrade. It is tested on kind. Autoscaling, disruption budgets, network
policies and guides for each cloud are planned for v1.0.

You need PostgreSQL 18 (the version we test) with the `pg_trgm` extension available, a bucket in S3, Azure Blob
Storage or Google Cloud Storage, and a registry for your images.

1. Build and push the images:

   ```
   docker build -f apps/api/Dockerfile --target runtime -t REGISTRY/support-app-api:0.1.0 .
   docker build -f apps/web/Dockerfile --target runtime -t REGISTRY/support-app-web:0.1.0 .
   docker push REGISTRY/support-app-api:0.1.0
   docker push REGISTRY/support-app-web:0.1.0
   ```

2. Create a Secret with the database address and a key that encrypts stored passwords and tokens. Percent-encode special
   characters in the database password. Keep a copy of the key: without it, those must be entered again.

   ```
   kubectl create secret generic support-app \
     --from-literal=SUPPORTAPP_DATABASE_URL='postgresql://USER:PASSWORD@HOST:5432/DATABASE?sslmode=require' \
     --from-literal=SUPPORTAPP_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
   ```

   Add storage credentials, such as `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`, unless you use
   workload identity through `serviceAccount.annotations`.

3. Write `my-values.yaml`:

   ```yaml
   image:
     api: REGISTRY/support-app-api
     web: REGISTRY/support-app-web
   publicUrl: https://support.example.com
   existingSecret: support-app
   env:
     SUPPORTAPP_STORAGE_URL: s3://my-bucket
     AWS_REGION: eu-central-1
   ingress:
     enabled: true
     className: my-ingress-class
     tlsSecret: support-example-com-tls
   ```

4. Install. The output explains how to create the first administrator.

   ```
   helm upgrade --install support-app deploy/helm/support-app -f my-values.yaml --wait
   ```

**Good to know**
- Pods need access to your mail servers, Jira or ServiceNow, if you use them. Webhooks from those systems arrive through the same ingress.
- Connect to PostgreSQL directly, or through a pooler in session mode. Live updates and the job queue
  use LISTEN/NOTIFY, which transaction mode breaks.
- Live updates keep a connection open. A proxy in front must not buffer responses, and should allow
  connections to stay idle for at least 30 seconds.

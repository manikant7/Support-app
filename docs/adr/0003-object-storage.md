# 3. Store files through obstore

**Status:** accepted

**Context.** Attachments must work on AWS, Azure, GCP and self-hosted systems. Azure Blob Storage
does not offer the S3 API.

**Decision.** Use `obstore`, which supports all three clouds directly. `SUPPORTAPP_STORAGE_URL`
selects the bucket, and credentials come from each cloud's usual variables or workload identity.
Compose uses SeaweedFS, because MinIO's community repository has been archived.

**Consequences.** No file is kept on a container's disk, so replicas are interchangeable. Only
SeaweedFS is tested so far. Real S3, Azure and GCP buckets are to be tested in M6.

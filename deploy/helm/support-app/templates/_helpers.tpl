{{- define "app.labels" -}}
app.kubernetes.io/name: {{ .Chart.Name }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ .Chart.Name }}-{{ .Chart.Version }}
{{- end }}

{{/* Call with (list $ "component"). */}}
{{- define "app.selector" -}}
{{- $root := index . 0 -}}
app.kubernetes.io/name: {{ $root.Chart.Name }}
app.kubernetes.io/instance: {{ $root.Release.Name }}
app.kubernetes.io/component: {{ index . 1 }}
{{- end }}

{{- define "app.host" -}}
{{- (urlParse .Values.publicUrl).host | splitList ":" | first -}}
{{- end }}

{{- define "app.containerSecurity" -}}
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities: { drop: [ALL] }
{{- end }}

{{- define "app.podSecurity" -}}
runAsNonRoot: true
seccompProfile: { type: RuntimeDefault }
{{- end }}

{{/* What the API, worker and migration containers share. */}}
{{- define "app.backend" -}}
image: "{{ .Values.image.api }}:{{ .Values.image.tag | default .Chart.AppVersion }}"
imagePullPolicy: {{ .Values.image.pullPolicy }}
securityContext:
  runAsUser: 10001
  {{- include "app.containerSecurity" . | nindent 2 }}
env:
  - name: SUPPORTAPP_PUBLIC_URL
    value: {{ required "Set publicUrl, for example https://support.example.com" .Values.publicUrl | quote }}
  {{- if not .Values.env.SUPPORTAPP_STORAGE_URL }}
  {{- fail "Set env.SUPPORTAPP_STORAGE_URL, for example s3://my-bucket" }}
  {{- end }}
  {{- range $name, $value := .Values.env }}
  - name: {{ $name }}
    value: {{ $value | quote }}
  {{- end }}
envFrom:
  - secretRef:
      name: {{ required "Set existingSecret to the name of a Secret holding SUPPORTAPP_DATABASE_URL" .Values.existingSecret }}
volumeMounts:
  - { name: tmp, mountPath: /tmp }
{{- end }}

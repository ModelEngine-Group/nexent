{{/* Shared environment and volumes for the API Deployment and deployment Job. */}}
{{- define "nexent-config.podSpec" -}}
{{- $skipCurrentMigrations := .skipCurrentMigrations -}}
{{- with .context -}}
{{- $global := default dict .Values.global -}}
{{- $sqlFileNames := default dict $global.sqlFileNames -}}
{{- $sharedStorage := default dict $global.sharedStorage -}}
{{- $workspaceStorage := default dict $sharedStorage.workspace -}}
{{- $skillsStorage := default dict $sharedStorage.skills -}}
{{- $memoryPluginsStorage := default dict $sharedStorage.memoryPlugins -}}
{{- $logsStorage := default dict $sharedStorage.logs -}}
{{- $sshKeysStorage := default dict $sharedStorage.sshKeys -}}
{{- $sshKeysClaim := ternary (default "nexent-ssh-keys" $sshKeysStorage.existingClaim) "nexent-ssh-keys" (eq $sharedStorage.mode "existing") -}}
{{- $mountSshKeys := dig "deploymentComponents" "application" true $global -}}
serviceAccountName: {{ .Values.serviceAccount.name }}
containers:
  - name: nexent-config
    image: "{{ .Values.images.backend.repository }}:{{ .Values.images.backend.tag }}"
    imagePullPolicy: {{ .Values.images.backend.pullPolicy }}
    ports:
      - containerPort: 5010
        name: http
    command:
      - /opt/nexent/scripts/start-backend.sh
      - python
      - -m
      - backend.http.config_service
    envFrom:
      - configMapRef:
          name: nexent-config
      - secretRef:
          name: nexent-env
      - secretRef:
          name: nexent-monitoring-env
      - secretRef:
          name: nexent-secrets
    env:
      - name: GATEWAY_AUTH_ENABLED
        value: "true"
{{ include "nexent.backendPlatformEnv" . | indent 6 }}
      - name: NEXENT_SQL_STARTUP_MODE
        value: "migrate"
      - name: NEXENT_SQL_SKIP_IF_CURRENT
        value: {{ $skipCurrentMigrations | quote }}
      - name: PROJECT_CONFIG_DIR
        value: "/mnt/nexent-data/project-config"
      - name: FILE_UPLOAD_SIZE_LIMIT
        value: {{ default "10" .Values.config.fileUploadSizeLimit | quote }}
      - name: NEXENT_RECOVERY_MODE
        value: "fixed_replicas"
      - name: DEPLOYMENT_VERSION
        value: {{ .Values.global.deploymentVersion | quote }}
      - name: skip_proxy
        value: {{ .Values.config.skipProxy | quote }}
      - name: UMASK
        value: {{ .Values.config.umask | quote }}
    startupProbe:
      httpGet:
        path: /health/live
        port: 5010
      initialDelaySeconds: {{ .Values.probes.startup.initialDelaySeconds }}
      periodSeconds: {{ .Values.probes.startup.periodSeconds }}
      timeoutSeconds: {{ .Values.probes.startup.timeoutSeconds }}
      failureThreshold: {{ .Values.probes.startup.failureThreshold }}
    livenessProbe:
      httpGet:
        path: /health/live
        port: 5010
      initialDelaySeconds: 10
      periodSeconds: 10
    readinessProbe:
      httpGet:
        path: /health/ready
        port: 5010
      initialDelaySeconds: 5
      periodSeconds: 5
    volumeMounts:
      - name: nexent-project-config
        mountPath: /mnt/nexent-data/project-config
      - name: nexent-sql-files
        mountPath: /opt/nexent/sql
        readOnly: true
{{- if $mountSshKeys }}
      - name: nexent-ssh-keys
        mountPath: /opt/ssh-keys
        readOnly: true
{{- end }}
      - name: nexent-workspace
        mountPath: /mnt/nexent
      - name: nexent-skills
        mountPath: /mnt/nexent-data/skills
      - name: nexent-memory-plugins
        mountPath: /mnt/nexent-data/memory-provider-plugins
      - name: nexent-logs
        mountPath: /mnt/nexent-data/logs
      - name: nexent-trajectory
        mountPath: {{ default "/mnt/nexent-data/trajectory" .Values.global.monitoring.trajectoryRootDir | quote }}
    resources:
      requests:
        memory: {{ .Values.resources.backend.requests.memory }}
        cpu: {{ .Values.resources.backend.requests.cpu }}
      limits:
        memory: {{ .Values.resources.backend.limits.memory }}
        cpu: {{ .Values.resources.backend.limits.cpu }}
volumes:
  - name: nexent-project-config
    persistentVolumeClaim:
      claimName: {{ default "nexent-project-config" (default dict $sharedStorage.projectConfig).existingClaim }}
  - name: nexent-sql-files
    configMap:
      name: nexent-sql-files
      items:
        - key: init.sql
          path: init.sql
        - key: migrations-.keep
          path: migrations/.keep
{{ range $name := default (list) $sqlFileNames.migrations }}
        - key: {{ printf "migrations-%s" $name | quote }}
          path: {{ printf "migrations/%s" $name | quote }}
{{ end }}
{{- if $mountSshKeys }}
  - name: nexent-ssh-keys
    persistentVolumeClaim:
      claimName: {{ $sshKeysClaim | quote }}
      readOnly: true
{{- end }}
  - name: nexent-workspace
    persistentVolumeClaim:
      claimName: {{ default "nexent-workspace" $workspaceStorage.existingClaim }}
  - name: nexent-skills
    persistentVolumeClaim:
      claimName: {{ default "nexent-skills" $skillsStorage.existingClaim }}
  - name: nexent-memory-plugins
    persistentVolumeClaim:
      claimName: {{ default "nexent-memory-plugins" $memoryPluginsStorage.existingClaim }}
  - name: nexent-logs
    persistentVolumeClaim:
      claimName: {{ default "nexent-logs" $logsStorage.existingClaim }}
  - name: nexent-trajectory
    persistentVolumeClaim:
      claimName: {{ default "nexent-trajectory" (default dict .Values.global.sharedStorage.trajectory).existingClaim }}
{{- end -}}
{{- end -}}

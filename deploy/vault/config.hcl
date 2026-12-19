# OpenBao server for a single-host pilot. Reachable only on the compose network (no published port).
# For production see docs/deployment.md: TLS on the listener and auto-unseal with your cloud KMS or HSM.
# Integrated storage (Raft) on one node; the data directory is the vault-data volume.
storage "raft" {
  path    = "/openbao/file"
  node_id = "shadowpf-1"
}

listener "tcp" {
  address     = "0.0.0.0:8200"
  tls_disable = true # traffic never leaves the private compose network; enable TLS when it does
}

disable_mlock = true # containers cannot lock memory without IPC_LOCK; the host must not swap to disk
ui            = false
api_addr      = "http://vault:8200"
cluster_addr  = "http://vault:8201"

# Every request to the vault is logged (secret values are HMAC-hashed, never written in clear).
audit "file" "file" {
  options {
    file_path = "/openbao/logs/audit.log"
  }
}

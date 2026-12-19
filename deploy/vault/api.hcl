# The API reads its settings and reads or replaces the AI key (an administrator sets it from the app).
path "secret/data/shadowpf/app" { capabilities = ["read"] }
path "secret/data/shadowpf/ai"  { capabilities = ["read", "create", "update"] }

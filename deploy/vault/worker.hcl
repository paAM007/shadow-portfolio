# The batch worker, migrations and the demo seed only read.
path "secret/data/shadowpf/app" { capabilities = ["read"] }
path "secret/data/shadowpf/ai"  { capabilities = ["read"] }

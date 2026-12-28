#!/usr/bin/env bash
# Besu 镜像带有 Bash。直接查询本机 JSON-RPC，检查服务是否能返回区块高度。
set -euo pipefail
body='{"jsonrpc":"2.0","id":1,"method":"eth_blockNumber","params":[]}'
exec 3<>/dev/tcp/127.0.0.1/8545
printf 'POST / HTTP/1.1\r\nHost: localhost\r\nContent-Type: application/json\r\nContent-Length: %s\r\nConnection: close\r\n\r\n%s' "${#body}" "$body" >&3
response=''
while IFS= read -r -t 3 line <&3 || [[ -n "$line" ]]; do
    response+="$line"
done
[[ "$response" == *'"result":"0x'* ]]

"""核验离线交付的信任根；不验证远端RPC或共识。"""
import argparse
import hashlib
import json
from pathlib import Path
from jsonschema import Draft202012Validator

def validate(raw, expected):
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError('信任根与带外固定摘要不符')
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result: raise ValueError('重复字段')
            result[key] = value
        return result
    value = json.loads(raw.decode('utf-8'), object_pairs_hook=unique)
    schema = json.loads(Path(__file__).with_name('trust-root.schema.json').read_text(encoding='utf-8'))
    Draft202012Validator(schema).validate(value)
    if value['network_id'] != value['chain_id']: raise ValueError('network/chain ID不一致')
    if value['checkpoint_block'] < value['deployment_block']: raise ValueError('检查点早于部署')
    identities = set()
    for publisher in value['publishers']:
        if publisher['key_id'] in identities: raise ValueError('重复key ID')
        identities.add(publisher['key_id'])
        if publisher['through_block'] is not None and publisher['through_block'] < publisher['from_block']:
            raise ValueError('无效发布者区块窗口')
    return value

if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('root', type=Path)
    parser.add_argument('--expected-sha256', required=True)
    args=parser.parse_args()
    validate(args.root.read_bytes(), args.expected_sha256)
    print('PASS: 信任根文件、schema与带外摘要一致；尚未验证RPC/区块共识')

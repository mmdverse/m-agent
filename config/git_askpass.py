import os, sys
prompt = sys.argv[1] if len(sys.argv) > 1 else ''
if 'Username' in prompt: print('x-access-token')
else: print(os.environ.get('M_AGENT_GIT_TOKEN', ''))

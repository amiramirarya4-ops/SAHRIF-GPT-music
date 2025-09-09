import os
os.environ.setdefault('REDIS_URL', 'memory://')

from tasks import full_download_workflow

try:
    r = full_download_workflow.delay(chat_id=1, track_info={'title':'t','artist':'a','album':'al','query':'t a'}, spotify_track_id='x', status_message_id=1, trace_id='t')
    print('delay ok:', type(r).__name__)
except Exception as e:
    print('delay failed:', repr(e))


from src.storage.migration import execute,LOCK

if __name__=='__main__':
 with LOCK:execute('verify')

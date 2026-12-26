import os

# Render sets $PORT; bind to it on all interfaces. Reading it here avoids
# relying on shell expansion of $PORT in the start command.
bind = f"0.0.0.0:{os.environ.get('PORT', '10000')}"
workers = 1
threads = 4
timeout = 120

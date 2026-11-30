"""Driver station that runs on the Windows laptop."""

APP_NAME = "Differential Swerve Driver Station"
APP_ID = "DifferentialSwerve.DriverStation"   # Windows AppUserModelID: taskbar grouping and icon
__version__ = "1.0.0"

# Which commit the app was built from, e.g. "a1b2c3d". packaging\build.ps1 writes station/_build.py
# before each build; running from source there is no stamp, so this stays empty.
try:
    from station._build import BUILD
except ImportError:
    BUILD = ""

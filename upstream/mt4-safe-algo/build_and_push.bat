@echo off
echo Starting Docker Build...
docker build -t registry.qmlab.io/8nite/mt4-safe-algo:latest . > build_output.log 2>&1
if %ERRORLEVEL% NEQ 0 (
    echo Build failed.
    exit /b %ERRORLEVEL%
)
echo Build successful, pushing...
docker push registry.qmlab.io/8nite/mt4-safe-algo:latest >> build_output.log 2>&1
echo Done.

@echo off
rem ============================================================
rem  V100-S23 开关机助手
rem  本文件为 GBK 编码（中文 Windows 直接双击可用）。
rem  若用编辑器改成 UTF-8，中文会变乱码。
rem
rem  用法：
rem    v100.bat              菜单（双击）
rem    v100.bat on           开机：WOL 唤醒 + 等 ping + 等引擎就绪
rem    v100.bat off          关机：确认后走完整前置流程
rem    v100.bat off -y       关机，跳过确认
rem    v100.bat status       查看运行状态
rem
rem  注意：开了 enabledelayedexpansion 之后，echo 里的感叹号会被当成
rem  变量展开而吞掉（"[!]" 会输出成 "[]"），所以本文件不用感叹号做装饰。
rem ============================================================
setlocal enabledelayedexpansion
title V100-S23 开关机

set "ROOT=%~dp0"
set "HOST=192.168.1.53"
set "SUSER=ubuntu"
set "SH_OFF=%ROOT%tools\v100-shutdown.sh"
set "SH_BOOT=%ROOT%tools\v100-boot-check.sh"
set "SH_ST=%ROOT%tools\v100-status.sh"

rem SSH 公共参数：BatchMode 保证不会卡在密码提示上
set "SSHOPT=-o BatchMode=yes -o ConnectTimeout=6 -o StrictHostKeyChecking=accept-new -o LogLevel=ERROR"
set "SSH=ssh %SSHOPT% %SUSER%@%HOST%"

rem ---------- 参数 ----------
set "ACT=%~1"
set "YES=0"
if /i "%~1"=="-y" (set "ACT=off" & set "YES=1")
if /i "%~2"=="-y" set "YES=1"

if /i "%ACT%"=="on" goto do_on
if /i "%ACT%"=="off" goto do_off
if /i "%ACT%"=="status" goto do_status
if not "%ACT%"=="" (
  echo 未知参数: %ACT%
  echo 用法: v100.bat [on^|off^|status] [-y]
  goto end
)

rem ---------- 依赖自检 ----------
where ssh >nul 2>&1
if errorlevel 1 (
  echo   ERR 找不到 ssh.exe，请确认"OpenSSH 客户端"已安装并在 PATH
  goto end
)
for %%F in ("%SH_OFF%" "%SH_BOOT%" "%SH_ST%") do (
  if not exist "%%~F" (
    echo   ERR 缺少脚本: %%~F
    goto end
  )
)

rem ============================================================
:menu
cls
call :banner
call :menu_body
set "CH="
set /p "CH=  请选择 [1/2/3/0] : "
if "%CH%"=="1" goto do_on
if "%CH%"=="2" goto do_off
if "%CH%"=="3" goto do_status
if "%CH%"=="0" goto end
goto menu

rem ============================================================
:banner
echo ==========================================================
echo    V100-S23   qwen3.8-27b   %HOST%
echo ==========================================================
call :probe
if "!ONLINE!"=="1" (
  echo    当前：在线
) else (
  echo    当前：离线
)
goto :eof

:menu_body
echo.
echo    [1] 开机（WOL 唤醒 + 等待引擎就绪）
echo    [2] 关机（冻结账本 + 置 WOL + poweroff）
echo    [3] 查看运行状态
echo    [0] 退出
echo.
goto :eof

rem ---------- 探测在线：必须看到 TTL= 才算通 ----------
rem Windows 的 ping 对 "Destination host unreachable" 也返回 0，
rem 只看 errorlevel 会把"已关机但路由可达"误判成在线。
:probe
set "ONLINE=0"
ping -n 1 -w 1000 %HOST% 2>nul | find "TTL=" >nul
if not errorlevel 1 set "ONLINE=1"
goto :eof

rem ---------- 等待接入：%1 次，每次约 2 秒 ----------
:wait_ping
set /a _n=0
:wp_loop
call :probe
if "!ONLINE!"=="1" goto :eof
set /a _n+=1
if !_n! geq %1 goto :eof
<nul set /p "=."
ping -n 3 127.0.0.1 >nul 2>&1
goto wp_loop

rem ---------- 等待 sshd：%1 次，每次约 2 秒 ----------
:wait_ssh
set "SSHOK=0"
set /a _m=0
:ws_loop
%SSH% "echo SSH_READY" 2>nul | find "SSH_READY" >nul
if errorlevel 1 goto ws_next
set "SSHOK=1"
goto :eof
:ws_next
set /a _m+=1
if !_m! geq %1 goto :eof
<nul set /p "=."
ping -n 3 127.0.0.1 >nul 2>&1
goto ws_loop

rem ---------- 等待离线：%1 次，每次约 2 秒 ----------
:wait_offline
set /a _o=0
:wo_loop
call :probe
if "!ONLINE!"=="0" goto :eof
set /a _o+=1
if !_o! geq %1 goto :eof
<nul set /p "=."
ping -n 3 127.0.0.1 >nul 2>&1
goto wo_loop

rem ============================================================
:do_on
cls
call :banner
if "!ONLINE!"=="1" (
  echo   [注意] 机器已经在线，跳过唤醒步骤。
  goto on_wait_ready
)
echo   [1/4] 发送 WOL magic packet
where python >nul 2>&1
if errorlevel 1 (
  echo         ERR 找不到 python，请确认 Python 在 PATH
  goto end
)
python "%ROOT%tools\wake-v100.py"
if errorlevel 1 (
  echo         ERR 唤醒包发送失败
  goto end
)
echo.
echo   [2/4] 等待主机响应 ping（最多 120 秒）
call :wait_ping 60
if "!ONLINE!"=="0" (
  echo.
  echo         ERR 超时未 ping 通，请检查：
  echo           1^) 上次关机前 WOL 是否设为 g
  echo           2^) 网线 / 电源 / 交换机
  goto end
)
echo         OK 已 ping 通
echo.
echo   [3/4] 等待 SSH 就绪（最多 40 秒）
call :wait_ssh 20
if "!SSHOK!"=="0" (
  echo.
  echo         ERR SSH 未就绪
  goto end
)
echo         OK SSH 可用

:on_wait_ready
echo.
echo   [4/4] 等待推理引擎加载权重（最多 120 秒）
%SSH% "bash -s" < "%SH_BOOT%"
set "RC=!errorlevel!"
if not "!RC!"=="0" (
  echo.
  echo         ERR 引擎未就绪（rc=!RC!）
  goto end
)
echo.
%SSH% "bash -s" < "%SH_ST%"
echo.
echo   OK 开机完成
goto end

rem ============================================================
:do_off
cls
call :banner
if "!ONLINE!"=="0" (
  echo   [注意] 机器已经离线，无需关机。
  goto end
)
echo.
if "%YES%"=="1" goto off_go
set "OK="
set /p "OK=  确认关机? [y/N] : "
if /i not "!OK!"=="y" (
  echo   已取消。
  goto end
)

:off_go
echo.
echo   [1/4] 执行关机前置（停采集 / 冻结账本 / 置 WOL）
%SSH% "bash -s" < "%SH_OFF%"
set "RC=!errorlevel!"
echo.
if "!RC!"=="0" goto off_wait
if "!RC!"=="10" goto off_busy
if "!RC!"=="1" (
  echo   ERR WOL 设置失败，已中止关机（否则下次唤不醒）
  goto end
)
if "!RC!"=="2" (
  echo   ERR 账本完整性检查未通过，已中止关机
  goto end
)
if "!RC!"=="255" (
  echo   ERR SSH 连接失败
  goto end
)
echo   ERR 关机脚本返回异常码 !RC!
goto end

:off_busy
echo   [注意] 有在途请求，脚本已中止。
set "F="
set /p "F=  仍要强制关机? [y/N] : "
if /i not "!F!"=="y" (
  echo   已取消。
  goto end
)
echo.
%SSH% "FORCE=1 bash -s" < "%SH_OFF%"
set "RC=!errorlevel!"
echo.
if not "!RC!"=="0" (
  echo   ERR 强制关机失败（rc=!RC!）
  goto end
)

:off_wait
echo   [2/4] 等待主机离线（最多 60 秒）
call :wait_offline 30
if "!ONLINE!"=="1" (
  echo.
  echo   ERR 60 秒后仍能 ping 通，关机可能没生效，请登录查看
  goto end
)
echo.
echo   OK 已离线
echo.
echo   [3/4] WOL 已置 g，可随时用 [1] 唤醒
echo   [4/4] 账本已 checkpoint，WAL 已合并
goto end

rem ============================================================
:do_status
cls
call :banner
if "!ONLINE!"=="0" (
  echo.
  echo   机器离线（ping 不通），无法查询状态。
  goto end
)
echo.
echo   拉取状态...
echo.
%SSH% "bash -s" < "%SH_ST%"
set "RC=!errorlevel!"
if not "!RC!"=="0" echo   （SSH 返回 rc=!RC!）
goto end

rem ============================================================
:end
echo.
if "%~1"=="" pause
endlocal

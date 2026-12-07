@echo off
rem Keep batch content ASCII-only: cmd.exe parses .cmd files with the OEM code page,
rem so non-ASCII text inside a batch file breaks parsing on non-UTF-8 consoles.
call "%~dp0gui.cmd" %*

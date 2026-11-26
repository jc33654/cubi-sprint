-- The Sprint app: the sprint panel in the default browser, on a Mac without Cubi. Opening it starts
-- sprint's server (bin/sprint-app runs serve.py tied to this app: it stops when the app ends, quit
-- or crashed) and opens the panel; clicking it in the Dock opens the panel again; quitting it stops
-- the server. Built on the user's Mac by scripts/install.sh with osacompile -s (stays open).
global serverPid, panelURL, appPid

on run
	set launcher to POSIX path of (path to application support folder from user domain) & "cubi/plugins/sprint/bin/sprint-app"
	-- do shell script's shell is a child of this app.
	set appPid to do shell script "echo $PPID"
	try
		set answer to do shell script "/usr/bin/python3 -I " & quoted form of launcher & " " & appPid
	on error why
		display alert "Sprint 開不起來" message why as critical
		quit
		return
	end try
	set serverPid to paragraph 1 of answer
	set panelURL to paragraph 2 of answer
	open location panelURL
end run

on reopen
	open location panelURL
end reopen

-- The server ended on its own (it crashed, or was stopped from outside): the app goes too, so that
-- a Sprint in the Dock always means a panel that answers. Its pid is checked together with this
-- app's pid in its command line, so another process given that pid later is not taken for it.
on idle
	try
		do shell script "/bin/ps -o command= -p " & serverPid & " | /usr/bin/grep -q -- '--owner " & appPid & "$'"
	on error
		quit
	end try
	return 5
end idle

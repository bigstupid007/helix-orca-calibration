-- SPDX-License-Identifier: GPL-3.0-or-later
-- The native Start and result-dialog pattern comes from Preston Brown's
-- calibration-bridge example. Phase 2 uses one durable, mock-only job.
local SCHEMA = "helix-orca-temperature/v2"
local INBOX = "helixscreen/plugins/inbox/"
local SCREEN = "helixscreen/plugins/screen/orcacal-phase2.json"
local ACTIVE = {printing = true, paused = true, preheating = true}
local TERMINAL = {done = true, failed = true}
local VALUES = {195, 200, 205, 210, 215, 220, 225, 230, 235, 240, 245}

local start_index = helix.subject.int("start_index", 6)
local end_index = helix.subject.int("end_index", 4)
local choice = helix.subject.int("choice", 0)
local can_prepare = helix.subject.int("can_prepare", 0)
local can_start = helix.subject.int("can_start", 0)
local can_pick = helix.subject.int("can_pick", 0)
local status = helix.subject.string("status", "Waiting for the isolated Orca connection…")
local context = helix.subject.string("context", "Offline mock · filament slot 1")
local file_label = helix.subject.string("file_label", "")

local run = helix.storage.get("run")
local session
local dialog
local overlay
local poll_busy = false
local armed = false
local accepted = false
local latest_print
local elapsed = 0

local function render(message)
    local phase = run and run.phase
    can_prepare:set((not phase or TERMINAL[phase]) and 1 or 0)
    can_start:set(phase == "ready" and 1 or 0)
    can_pick:set(phase == "complete" and 1 or 0)
    if run and run.preset then
        context:set(run.preset .. " · slot 1 · original " .. run.current .. "°C")
        file_label:set(run.file)
    else
        context:set("Offline mock · filament slot 1")
        file_label:set("")
    end
    status:set(message or (run and run.message) or "Choose a range and prepare the Temperature tower.")
end

local function save(phase, message)
    run.phase = phase
    run.message = message
    helix.storage.set("run", run)
    render()
end

local function object(root)
    if type(root) ~= "string" then return nil end
    local ok, decoded = pcall(helix.json.decode, root)
    if ok and type(decoded) == "table" then return decoded end
end

local function read(path)
    return object(helix.moonraker.download("config", path))
end

local function rpc(method, params)
    local reply, err = helix.moonraker.call(method, params)
    return type(reply) == "table" and (reply.result or reply) or reply, err
end

local function mock()
    if helix.printer.get("connected") ~= true or helix.printer.get("klippy_state") ~= "ready" then
        return false
    end
    local data = rpc("machine.system_info")
    local distribution = data and data.system_info and data.system_info.distribution
    return distribution and distribution.name == "Ubuntu 22.04 LTS (mock)"
end

local function same_job(msg)
    return msg and run and msg.schema == SCHEMA and msg.session == session
        and msg.sequence == run.sequence and msg.job == run.job
        and msg.start == run.start and msg["end"] == run["end"]
end

local function same_file(msg)
    return msg.file == run.file and msg.digest == run.digest and msg.bytes == run.bytes
end

local function ready(msg)
    return type(msg.digest) == "string" and #msg.digest == 64 and msg.digest:match("^[0-9a-f]+$")
        and msg.file == "phase2-" .. run.job .. "-" .. msg.digest .. ".gcode"
        and type(msg.bytes) == "number" and msg.bytes > 0 and msg.bytes <= 8 * 1024 * 1024
        and type(msg.preset) == "string" and #msg.preset <= 64
        and type(msg.current) == "string" and msg.current:match("^%d+$")
end

local function pick_result()
    if dialog or not run or run.phase ~= "complete" then return end
    local options = {}
    for value = run.start, run["end"], -5 do
        options[#options + 1] = value .. "°C"
    end
    dialog = helix.ui.dialog("orcacal-phase2__result", {
        opts = table.concat(options, "\n"),
        on_close = function() dialog = nil end,
    })
end

local function observe_print(stats)
    if not stats or not run or (run.phase ~= "starting" and run.phase ~= "printing") then return end
    if helix.printer.get("connected") ~= true or helix.printer.get("klippy_state") ~= "ready" then return end
    local filename, phase = stats.filename, stats.state
    if ACTIVE[phase] and filename and filename ~= "" and filename ~= run.file then
        armed = false
        save("interrupted", "Another job is active. Request a fresh Temperature test.")
    elseif filename == run.file and phase == "printing" and accepted and run.phase == "starting" then
        save("printing", "Mock printer is running the Temperature tower.")
    elseif filename == run.file and run.phase == "printing" and phase == "printing"
            and type(stats.print_duration) == "number" then
        if stats.print_duration < elapsed then
            save("interrupted", "The mock print restarted. Request a fresh test.")
        else
            elapsed = stats.print_duration
        end
    elseif phase == "complete" and filename == run.file and run.phase == "printing" and accepted
            and type(stats.print_duration) == "number" and stats.print_duration > 0 then
        run.completion = filename
        save("complete", "Mock print completed. Pick a temperature.")
        pick_result()
    elseif run.phase == "printing" and (
            phase == "standby" or phase == "error" or phase == "cancelled"
            or (phase == "complete" and filename ~= run.file)) then
        save("interrupted", "The matching mock print did not complete. Request a fresh test.")
    end
end

local function lost_printer()
    if session and run and (run.phase == "starting" or run.phase == "printing") then
        armed, accepted = false, false
        save("interrupted", "The mock connection dropped during the run. Request a fresh test.")
    end
end

helix.printer.watch("connected", function(connected)
    if connected == false then lost_printer() end
end)
helix.printer.watch("klippy_state", function(state)
    if state ~= "ready" then lost_printer() end
end)

helix.moonraker.subscribe({
    print_stats = {"state", "filename", "print_duration"},
}, function(data, snapshot)
    if snapshot then latest_print = nil end
    if data.print_stats then
        latest_print = latest_print or {}
        for key, value in pairs(data.print_stats) do latest_print[key] = value end
        observe_print(latest_print)
    end
end)

local function tick()
    if not session then
        if not mock() then return end
        local binding = read(INBOX .. "authority.json")
        if not binding or binding.schema ~= SCHEMA or type(binding.session) ~= "string"
                or #binding.session ~= 32 or not binding.session:match("^[0-9a-f]+$") then return end
        session = binding.session
        if run and not same_job(run) then
            status:set("The retained job belongs to a different offline session.")
            can_prepare:set(0)
            can_start:set(0)
            can_pick:set(0)
            return
        end
        render()
    end
    if not run or run.session ~= session then return end

    if run.phase == "printing" and not accepted then
        save("interrupted", "The screen restarted during the mock print. Request a fresh test.")
    end
    if run.phase == "starting" then
        if not mock() or not latest_print then return end
        if not armed then
            -- A crash before the native start's acceptance cannot safely retry it.
            if not accepted then save("interrupted", "Start was interrupted. Request a fresh test.") end
            return
        end
        local disk = read(SCREEN)
        if not disk or not same_job(disk.run) or disk.run.phase ~= "starting" or not same_file(disk.run) then return end
        armed = false
        if ACTIVE[latest_print.state] then
            save("interrupted", "The mock printer is busy. Request a fresh test.")
            return
        end
        local files = rpc("server.files.list", {root = "gcodes"})
        local found = false
        for _, entry in ipairs(files or {}) do
            if entry.path == run.file and entry.size == run.bytes then found = true end
        end
        if run.phase ~= "starting" then return end
        if not found or ACTIVE[latest_print.state] then
            save("interrupted", "The matching export is unavailable. Request a fresh test.")
            return
        end
        local _, err = rpc("printer.print.start", {filename = run.file})
        if err then
            if run.phase == "starting" then save("interrupted", "Mock Start was refused. Request a fresh test.") end
            return
        end
        accepted = run.phase == "starting"
        observe_print(latest_print)
        return
    end

    if run.phase ~= "requested" and run.phase ~= "chosen"
            and run.phase ~= "interrupted" and run.phase ~= "done" then return end
    local message = read(INBOX .. "orca.json")
    if not same_job(message) then return end
    if run.phase == "requested" and message.phase == "ready" and ready(message) then
        run.file, run.bytes, run.digest = message.file, message.bytes, message.digest
        run.preset, run.current = message.preset, message.current
        choice:set(0)
        save("ready", "Temperature tower ready. Start the mock print when ready.")
    elseif (run.phase == "chosen" or run.phase == "done") and message.phase == "applied"
            and same_file(message) and message.value == run.value then
        local delivery
        if message.live == true then
            delivery = run.preset .. " · " .. run.value .. "°C · last confirmed unsaved in Orca."
        elseif message.live == false then
            delivery = "Orca received the result earlier. Its current unsaved edit is absent."
        else
            delivery = "Orca received the result earlier. Current unsaved state is unavailable."
        end
        if delivery and run.message ~= delivery then save("done", delivery) end
    elseif (message.phase == "failed" or message.phase == "refused" or message.phase == "uncertain")
            and type(message.message) == "string" and (not run.file or same_file(message)) then
        save("failed", message.message)
    end
end

helix.timer.every(750, function()
    if poll_busy then return end
    poll_busy = true
    local ok, err = pcall(tick)
    poll_busy = false
    if not ok then
        helix.log.warn("Phase 2 mailbox: " .. tostring(err))
    end
end)

helix.ui.on("open", function()
    helix.ui.overlay("orcacal-phase2__wizard")
end)

helix.ui.on("temperature", function()
    if not overlay then
        overlay = helix.ui.overlay("orcacal-phase2__temperature", {
            on_close = function() overlay = nil end,
        })
    end
end)

helix.ui.on("prepare", function()
    if not session or (run and (run.session ~= session or not TERMINAL[run.phase])) then return end
    local start, finish = VALUES[start_index:get() + 1], VALUES[end_index:get() + 1]
    if not start or not finish or start <= finish then
        status:set("Choose a starting temperature above the ending temperature.")
        return
    end
    local sequence = run and run.sequence + 1 or 1
    if sequence > 1000 then return end
    accepted = false
    elapsed = 0
    run = {
        schema = SCHEMA, session = session, sequence = sequence,
        job = session .. "-" .. sequence, start = start, ["end"] = finish,
    }
    save("requested", "Waiting for Orca to prepare the native tower…")
end)

helix.ui.on("start", function()
    if not run or run.session ~= session or run.phase ~= "ready" then return end
    accepted = false
    armed = true
    save("starting", "Checking the exact job before mock Start…")
end)

helix.ui.on("pick", pick_result)
helix.ui.on("later", function() if dialog then dialog:close() end end)
helix.ui.on("accept", function()
    if not run or run.session ~= session or run.phase ~= "complete" then return end
    local value = run.start - choice:get() * 5
    if value < run["end"] or value > run.start then return end
    run.value = value
    save("chosen", "Waiting for Orca to apply the selected result…")
    if dialog then dialog:close() end
end)

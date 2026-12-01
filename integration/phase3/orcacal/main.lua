-- SPDX-License-Identifier: GPL-3.0-or-later
-- Native chooser and result dialogs follow Preston Brown's calibration bridge.
local SCHEMA = "helix-orca-temperature/v3"
local AGENT = "helix-orca-phase3"
local EVENT = "helix_orca_phase3.state.v1"
local KEY = "phase3_temperature"
local READY_WINDOW_MS = 8000
local IDLE = {standby = true, complete = true, cancelled = true}

local context = helix.subject.string("context", "")
local range_label = helix.subject.string("range_label", "")
local file_label = helix.subject.string("file_label", "")
local status = helix.subject.string("status", "")
local can_prepare = helix.subject.int("can_prepare", 0)
local can_pick = helix.subject.int("can_pick", 0)
local choice = helix.subject.int("choice", 0)
local run = helix.storage.get(KEY)
local invalid_saved_run = false
local offered
local ready_timer
local fresh = false
local dialog

local function connected()
    return helix.printer.get("connected") == true and helix.printer.get("klippy_state") == "ready"
end

local function render()
    local phase = run and run.phase
    local current = run or offered
    can_prepare:set(not invalid_saved_run and not run and offered and fresh and connected() and 1 or 0)
    can_pick:set(phase == "complete" and fresh and connected() and 1 or 0)
    context:set(current and current.preset .. " · slot 1 · original " .. current.current .. "°C"
        or "Waiting for the disposable Voron preset")
    range_label:set(current and current.start .. "–" .. current["end"] .. "°C tower" or "")
    file_label:set(run and run.file
        and phase ~= "verified" and ((phase ~= "ready" or fresh) and run.file or "") or "")
    if invalid_saved_run then
        status:set("The retained Phase 3 record is invalid. Preparation is closed.")
    elseif run and (phase == "ready" or phase == "complete") and (not fresh or not connected()) then
        status:set("Waiting to recheck this Temperature job with Orca.")
    else
        status:set((run and run.message) or (offered and fresh and "Prepare the tower in the isolated Orca session.")
            or "Waiting for the Phase 3 connection.")
    end
end

local function fresh_connection()
    fresh = true
    if ready_timer then ready_timer:cancel() end
    ready_timer = helix.timer.after(READY_WINDOW_MS, function()
        ready_timer = nil
        fresh = false
        render()
    end)
end

local function save(phase, message)
    run.phase = phase
    run.message = message
    helix.storage.set(KEY, run)
    render()
end

local function is_hex(value, length)
    return type(value) == "string" and #value == length and value:match("^[0-9a-f]+$") ~= nil
end

local function envelope(msg)
    return type(msg) == "table" and msg.schema == SCHEMA and is_hex(msg.session, 32)
        and msg.sequence == 1 and msg.job == msg.session .. "-1"
        and type(msg.start) == "number" and type(msg["end"]) == "number"
        and msg.start <= 300 and msg["end"] >= 150 and msg.start > msg["end"]
        and msg.start % 5 == 0 and msg["end"] % 5 == 0 and msg.start - msg["end"] <= 30
end

local function same_job(msg)
    return run and run.job == msg.job and run.start == msg.start and run["end"] == msg["end"]
end

local function valid_context(msg)
    return type(msg.preset) == "string" and #msg.preset > 0 and #msg.preset <= 100
        and type(msg.current) == "string" and msg.current:match("^%d+$") ~= nil
end

local function valid_file(msg)
    return is_hex(msg.digest, 64)
        and msg.file == "phase3-" .. msg.job .. "-" .. msg.digest .. ".gcode"
        and type(msg.bytes) == "number" and msg.bytes % 1 == 0 and msg.bytes > 0 and msg.bytes <= 8388608
        and type(msg.metadata_uuid) == "string" and #msg.metadata_uuid == 36
        and type(msg.modified) == "number" and msg.modified > 0
end

local function has_job_id(value)
    return type(value) == "string" and #value >= 6 and #value <= 16
        and value:match("^[0-9A-F]+$") ~= nil
end

local function same_file(msg)
    return msg.file == run.file and msg.digest == run.digest and msg.bytes == run.bytes
        and msg.metadata_uuid == run.metadata_uuid and msg.modified == run.modified
end

local function pick()
    if dialog or not run or run.phase ~= "complete" or not fresh or not connected() then return end
    local options = {}
    for value = run.start, run["end"], -5 do options[#options + 1] = value .. "°C" end
    dialog = helix.ui.dialog("orcacal__result", {
        opts = table.concat(options, "\n"),
        on_close = function() dialog = nil end,
    })
end

local function accept_ready(msg)
    if not valid_file(msg) or not valid_context(msg) or msg.preset ~= run.preset or msg.current ~= run.current
            or not connected() or not IDLE[helix.printer.get("print_state")] then return end
    local reply = helix.moonraker.call("server.files.metadata", {filename = msg.file})
    local metadata = type(reply) == "table" and (reply.result or reply)
    if not metadata or metadata.filename ~= msg.file or metadata.size ~= msg.bytes
            or metadata.uuid ~= msg.metadata_uuid or metadata.modified ~= msg.modified
            or metadata.job_id ~= nil or not connected() or not IDLE[helix.printer.get("print_state")] then return end
    if not same_job(msg) or (run.phase ~= "requested" and run.phase ~= "verified" and run.phase ~= "ready")
            or (run.phase ~= "requested" and not same_file(msg)) then return end
    fresh_connection()
    if run.phase == "requested" then
        run.file, run.digest, run.bytes = msg.file, msg.digest, msg.bytes
        run.metadata_uuid, run.modified = msg.metadata_uuid, msg.modified
        save("verified", "Waiting for the final file check before Print.")
    elseif run.phase == "verified" and msg.owner_ready == true then
        save("ready", "Ready. In Print Files, select this exact file and use the printer's Print button.")
    else
        render()
    end
end

local function delivery(msg)
    if msg.value ~= run.value or msg.history_job_id ~= run.history_job_id then return end
    local text
    if msg.unchanged == true then
        text = run.preset .. " already uses " .. run.value .. "°C."
    elseif msg.live == true then
        text = run.preset .. " · " .. run.value .. "°C · last confirmed unsaved in Orca."
    elseif msg.live == false then
        text = "Orca received the result earlier. Its current unsaved edit is absent."
    else
        text = "Orca received the result earlier. Current unsaved state is unavailable."
    end
    if run.message ~= text then save("done", text) end
end

local function receive(agent, msg)
    if invalid_saved_run or agent ~= AGENT or not envelope(msg) then return end
    local phase = msg.phase
    if phase == "offer" and not run and valid_context(msg) then
        offered = msg
        fresh_connection()
        render()
        return
    end
    if not same_job(msg) then return end
    if phase == "ready" and (run.phase == "requested" or run.phase == "verified" or run.phase == "ready") then
        accept_ready(msg)
    elseif phase == "printing" and (run.phase == "verified" or run.phase == "ready") and same_file(msg)
            and has_job_id(msg.history_job_id) then
        run.history_job_id = msg.history_job_id
        save("printing", "Moonraker identified the running Temperature print.")
    elseif phase == "complete" and same_file(msg) and has_job_id(msg.history_job_id)
            and msg.history_verified == true
            and (run.phase == "verified" or run.phase == "ready" or run.phase == "printing" or run.phase == "complete") then
        if run.history_job_id and run.history_job_id ~= msg.history_job_id then return end
        fresh_connection()
        if run.phase ~= "complete" then
            run.history_job_id = msg.history_job_id
            run.history_verified = true
            run.completion = run.file
            choice:set(0)
            save("complete", "The matching print completed. Inspect the tower and pick a temperature.")
            pick()
        else
            render()
        end
    elseif phase == "applied" and (run.phase == "chosen" or run.phase == "done") and same_file(msg) then
        delivery(msg)
    elseif (phase == "failed" or phase == "refused" or phase == "uncertain")
            and run.phase ~= "done" and type(msg.message) == "string"
            and #msg.message <= 256 and (not run.file or same_file(msg)) then
        save("failed", msg.message)
        if dialog then dialog:close() end
    end
end

if run ~= nil and (not envelope(run) or not valid_context(run) or
        (run.file and not valid_file(run)) or type(run.message) ~= "string") then
    invalid_saved_run, run = true, nil
end
helix.moonraker.on_agent_event(EVENT, receive)
helix.printer.watch("connected", function() render() end)
helix.printer.watch("klippy_state", function() render() end)

helix.ui.on("open", function() helix.ui.overlay("orcacal__wizard") end)
helix.ui.on("temperature", function() helix.ui.overlay("orcacal__temperature") end)
helix.ui.on("prepare", function()
    if invalid_saved_run or run or not offered or not fresh or not connected() then return end
    run = {
        schema = SCHEMA, session = offered.session, sequence = 1, job = offered.job,
        start = offered.start, ["end"] = offered["end"], preset = offered.preset, current = offered.current,
    }
    save("requested", "Waiting for Orca to generate, slice and export the tower.")
end)
helix.ui.on("pick", pick)
helix.ui.on("later", function() if dialog then dialog:close() end end)
helix.ui.on("accept", function()
    if not run or run.phase ~= "complete" or not fresh or not connected() then return end
    local value = run.start - choice:get() * 5
    if value < run["end"] or value > run.start then return end
    run.value = value
    save("chosen", "Waiting for Orca to apply the selected result.")
    if dialog then dialog:close() end
end)
render()

-- Server 4 only. Read two tiny files from root-controlled /run, outside request callbacks.
local state, checked = "hold", 0
local function read(path)
    local f, _, code = io.open(path, "r")
    if not f then
        if code == 2 then return "missing" end
        return "error"
    end
    local value = f:read(64)
    f:close()
    return value
end

local function route(now)
    local choice = read("/run/applyweek-gateway-route")
    if choice == "missing" or choice == "original\n" then return "original" end
    if choice ~= "local\n" then return "hold" end
    local stamp = tonumber(read("/run/applyweek-gateway-ready"))
    if stamp and stamp <= now and now - stamp <= 45 then return "local" end
    return "hold"
end

core.register_task(function()
    while true do
        local now = os.time()
        state = route(now)
        checked = now
        core.msleep(1000)
    end
end)

core.register_fetches("applyweek_route", function(txn)
    local now = os.time()
    if now < checked or now - checked > 3 then return "hold" end
    return state
end)

-- Local Resolve bridge for Denoise Assistant.
-- The desktop app replaces __DENOISE_MAILBOX_DIR__ when installing this file.
-- The bridge works without process-launch APIs. When Resolve exposes os.execute,
-- the script also opens the desktop helper; restricted editions must start it manually.

local MAILBOX_DIR = __DENOISE_MAILBOX_DIR__
local SEP = "\\"
local REQUEST_FILE = MAILBOX_DIR .. SEP .. "request.lua"
local RESPONSE_FILE = MAILBOX_DIR .. SEP .. "response.json"
local HEARTBEAT_FILE = MAILBOX_DIR .. SEP .. "heartbeat.txt"
local CLIENT_HEARTBEAT_FILE = MAILBOX_DIR .. SEP .. "client_heartbeat.txt"
local LAUNCH_REQUEST_FILE = MAILBOX_DIR .. SEP .. "launch.request"
local OWNER_FILE = MAILBOX_DIR .. SEP .. "owner.txt"
local SCRIPT_STATUS_FILE = MAILBOX_DIR .. SEP .. "script.status"
local PROGRESS_FILE = MAILBOX_DIR .. SEP .. "progress.json"
local APP_LAUNCH_COMMAND = __DENOISE_LAUNCH_COMMAND__

local globals = _G
local bmd_api = rawget(globals, "bmd")
local ffi_api = rawget(globals, "ffi")
local fusion = rawget(globals, "fusion") or rawget(globals, "fu")
if not fusion and bmd_api and type(bmd_api.scriptapp) == "function" then
    local ok, value = pcall(bmd_api.scriptapp, "Fusion")
    if ok then fusion = value end
end
if not fusion and type(rawget(globals, "Fusion")) == "function" then
    local ok, value = pcall(rawget(globals, "Fusion"))
    if ok then fusion = value end
end
local resolve = rawget(globals, "resolve")
if not resolve and bmd_api and type(bmd_api.scriptapp) == "function" then
    local ok, value = pcall(bmd_api.scriptapp, "Resolve")
    if ok then resolve = value end
end
if not resolve and type(rawget(globals, "Resolve")) == "function" then
    local ok, value = pcall(rawget(globals, "Resolve"))
    if ok then resolve = value end
end
local projectManager
local lastHeartbeat = 0

local function prepare_ffi()
    if not ffi_api or type(ffi_api.cdef) ~= "function" then return nil end
    pcall(ffi_api.cdef, [[
        typedef struct DenoiseAssistantFILE DenoiseAssistantFILE;
        DenoiseAssistantFILE *fopen(const char *path, const char *mode);
        size_t fread(void *buffer, size_t size, size_t count, DenoiseAssistantFILE *file);
        size_t fwrite(const void *buffer, size_t size, size_t count, DenoiseAssistantFILE *file);
        int fclose(DenoiseAssistantFILE *file);
        void Sleep(unsigned long milliseconds);
    ]])
    return ffi_api
end

local function file_exists(path)
    if bmd_api and type(bmd_api.fileexists) == "function" then
        local ok, value = pcall(bmd_api.fileexists, path)
        if ok and value then return true end
    end
    if fusion and type(fusion.OpenFile) == "function" then
        local ok, file = pcall(function() return fusion:OpenFile(path, 1) end)
        if ok and file then pcall(function() file:Close() end); return true end
    end
    local ffi = prepare_ffi()
    if ffi then
        local ok, file = pcall(function() return ffi.C.fopen(path, "rb") end)
        if ok and file ~= nil then ffi.C.fclose(file); return true end
    end
    return false
end

local function write_text(path, text)
    if fusion and type(fusion.OpenFile) == "function" then
        local ok, file = pcall(function() return fusion:OpenFile(path, 2) end)
        if ok and file then
            local writeOk = pcall(function() file:WriteLine(text) end)
            pcall(function() file:Close() end)
            if writeOk then return true end
        end
    end
    local ffi = prepare_ffi()
    if not ffi then return false end
    local ok, file = pcall(function() return ffi.C.fopen(path, "wb") end)
    if not ok or file == nil then return false end
    local contents = tostring(text) .. "\n"
    local writeOk, written = pcall(function() return ffi.C.fwrite(contents, 1, #contents, file) end)
    pcall(function() ffi.C.fclose(file) end)
    return writeOk and tonumber(written) == #contents
end

local function beat()
    local now = os.time()
    if now ~= lastHeartbeat then
        lastHeartbeat = now
        local heartbeatOk = write_text(HEARTBEAT_FILE, tostring(now))
        write_text(SCRIPT_STATUS_FILE,
            (heartbeatOk and "running|" or "heartbeat_write_failed|") .. tostring(now))
        return heartbeatOk
    end
    return true
end

local function read_text(path)
    if fusion and type(fusion.OpenFile) == "function" then
        local ok, file = pcall(function() return fusion:OpenFile(path, 1) end)
        if ok and file then
            local lines = {}
            while true do
                local lineOk, line = pcall(function() return file:ReadLine() end)
                if not lineOk or line == nil then break end
                lines[#lines + 1] = line
            end
            pcall(function() file:Close() end)
            return table.concat(lines)
        end
    end
    local ffi = prepare_ffi()
    if not ffi then return nil end
    local ok, file = pcall(function() return ffi.C.fopen(path, "rb") end)
    if not ok or file == nil then return nil end
    local chunks = {}
    local buffer = ffi.new("char[65536]")
    while true do
        local readOk, count = pcall(function() return ffi.C.fread(buffer, 1, 65536, file) end)
        if not readOk or tonumber(count) == 0 then break end
        chunks[#chunks + 1] = ffi.string(buffer, tonumber(count))
    end
    pcall(function() ffi.C.fclose(file) end)
    return table.concat(chunks)
end

local function wait_seconds(seconds)
    if bmd_api and type(bmd_api.wait) == "function" then
        return bmd_api.wait(seconds)
    end
    local ffi = prepare_ffi()
    local jit_api = rawget(globals, "jit")
    if ffi and jit_api and jit_api.os == "Windows" then
        local ok, kernel32 = pcall(ffi.load, "kernel32")
        if ok then return kernel32.Sleep(math.floor(seconds * 1000)) end
    end
    local deadline = os.clock() + seconds
    while os.clock() < deadline do end
end

local function trim_line_ending(value)
    return (value:gsub("[\r\n]+$", ""))
end

local function request_desktop_launch()
    local request = tostring(os.time()) .. "_" .. tostring({})
    if not write_text(LAUNCH_REQUEST_FILE, request) then
        print("[降噪助手] 无法写入桌面助手启动请求；请重新打开降噪助手后再运行脚本。")
    end
    local clientStamp = tonumber(trim_line_ending(read_text(CLIENT_HEARTBEAT_FILE) or ""))
    if clientStamp and os.time() - clientStamp >= 0 and os.time() - clientStamp <= 6 then
        return
    end
    local executor = os and os.execute
    if type(executor) == "function" then
        local ok, result = pcall(function() return executor(APP_LAUNCH_COMMAND) end)
        if not ok or result == nil or result == false or (type(result) == "number" and result ~= 0) then
            print("[降噪助手] 无法自动启动桌面软件，请手动打开降噪助手。")
        end
    else
        print("[降噪助手] Resolve 当前环境不允许脚本启动桌面软件，请先手动打开降噪助手。")
    end
end

write_text(SCRIPT_STATUS_FILE, "starting|" .. tostring(os.time()))
request_desktop_launch()

if not resolve then
    write_text(SCRIPT_STATUS_FILE, "resolve_api_failed|" .. tostring(os.time()))
    print("[降噪助手] 当前 Lua 环境没有可用的 Resolve 对象。")
    error("降噪助手：无法初始化 Resolve API。", 0)
end

local projectOk, projectObject = pcall(function() return resolve:GetProjectManager() end)
if not projectOk or not projectObject then
    write_text(SCRIPT_STATUS_FILE, "resolve_api_failed|" .. tostring(os.time()))
    print("[降噪助手] 无法读取 Resolve 项目管理器：" .. tostring(projectObject))
    error("降噪助手：无法读取 Resolve 项目管理器。", 0)
end
projectManager = projectObject

local function json_string(value)
    local out = {'"'}
    for i = 1, #value do
        local byte = value:byte(i)
        if byte == 34 then
            out[#out + 1] = '\\"'
        elseif byte == 92 then
            out[#out + 1] = "\\\\"
        elseif byte == 8 then
            out[#out + 1] = "\\b"
        elseif byte == 9 then
            out[#out + 1] = "\\t"
        elseif byte == 10 then
            out[#out + 1] = "\\n"
        elseif byte == 12 then
            out[#out + 1] = "\\f"
        elseif byte == 13 then
            out[#out + 1] = "\\r"
        elseif byte < 32 then
            out[#out + 1] = string.format("\\u%04x", byte)
        elseif byte >= 128 then
            -- Preserve Resolve's local ANSI/UTF-8 bytes as ASCII-only JSON.
            out[#out + 1] = string.format("\\u%04x", 0xE000 + byte)
        else
            out[#out + 1] = string.char(byte)
        end
    end
    out[#out + 1] = '"'
    return table.concat(out)
end

local function is_array(value)
    local count = 0
    local largest = 0
    for key in pairs(value) do
        if type(key) ~= "number" or key < 1 or key % 1 ~= 0 then
            return false
        end
        count = count + 1
        if key > largest then largest = key end
    end
    return count > 0 and largest == count
end

local function json_encode(value)
    local kind = type(value)
    if value == nil then return "null" end
    if kind == "boolean" then return value and "true" or "false" end
    if kind == "number" then return tostring(value) end
    if kind == "string" then return json_string(value) end
    if kind ~= "table" then return json_string(tostring(value)) end
    local out = {}
    if is_array(value) then
        for i = 1, #value do out[#out + 1] = json_encode(value[i]) end
        return "[" .. table.concat(out, ",") .. "]"
    end
    for key, item in pairs(value) do
        out[#out + 1] = json_string(tostring(key)) .. ":" .. json_encode(item)
    end
    return "{" .. table.concat(out, ",") .. "}"
end

local function write_progress(requestId, percent, stage)
    write_text(PROGRESS_FILE, json_encode({ id = requestId, progress = percent, stage = stage }))
end

local function reply(requestId, ok, value)
    local envelope
    if ok then
        envelope = { id = requestId, ok = true, result = value or {} }
    else
        envelope = { id = requestId, ok = false, error = tostring(value or "Resolve 请求失败") }
    end
    write_text(RESPONSE_FILE, json_encode(envelope))
end

local function get_context(timelineId, expectedProjectId)
    local project = projectManager:GetCurrentProject()
    if not project then error("请先在 DaVinci Resolve 中打开一个项目。") end
    local projectId = project:GetUniqueId()
    if expectedProjectId and expectedProjectId ~= "" and expectedProjectId ~= projectId then
        error("Resolve 当前项目已改变。请刷新时间线后重新开始。")
    end
    local activeTimeline = project:GetCurrentTimeline()
    local timeline = activeTimeline
    if timelineId and timelineId ~= "" then
        local activeId = activeTimeline and activeTimeline:GetUniqueId() or nil
        if activeId ~= timelineId then
            timeline = nil
            for index = 1, (project:GetTimelineCount() or 0) do
                local candidate = project:GetTimelineByIndex(index)
                if candidate and candidate:GetUniqueId() == timelineId then
                    timeline = candidate
                    break
                end
            end
        end
    end
    if not timeline then error("所选时间线已不存在。请刷新时间线后重新开始。") end
    local frameRate = tonumber(timeline:GetSetting("timelineFrameRate"))
    if not frameRate or frameRate <= 0 then error("无法读取时间线帧率。") end
    return project, timeline, frameRate, activeTimeline, projectId
end

local function activate_timeline(project, timeline, previousTimeline)
    local targetId = timeline and timeline:GetUniqueId() or nil
    local previousId = previousTimeline and previousTimeline:GetUniqueId() or nil
    if targetId ~= previousId then
        local ok, selected = pcall(function() return project:SetCurrentTimeline(timeline) end)
        if not ok or selected ~= true then
            error("Resolve 无法切换到选定时间线。请在 Resolve 中打开它后再试。")
        end
    end
end

local function get_timeline_info()
    local project, timeline, frameRate, _activeTimeline, projectId = get_context()
    local audioTracks = {}
    local count = timeline:GetTrackCount("audio") or 0
    for index = 1, count do
        local name = "A" .. tostring(index)
        pcall(function()
            local trackName = timeline:GetTrackName("audio", index)
            if type(trackName) == "string" and trackName ~= "" then name = trackName end
        end)
        local enabled = true
        pcall(function() enabled = timeline:GetIsTrackEnabled("audio", index) ~= false end)
        audioTracks[#audioTracks + 1] = { index = index, name = name, enabled = enabled }
    end
    return {
        projectName = project:GetName() or "",
        projectId = projectId,
        timelineName = timeline:GetName() or "",
        timelineId = timeline:GetUniqueId(),
        frameRate = frameRate,
        startFrame = timeline:GetStartFrame(),
        endFrame = timeline:GetEndFrame(),
        audioTracks = audioTracks,
    }
end

local function get_export_range(timeline, payload)
    local timelineStart = timeline:GetStartFrame()
    local timelineEnd = timeline:GetEndFrame()
    if payload.exportRange == "inout" then
        local marks = timeline:GetMarkInOut()
        local marker = marks and (marks.audio or marks.video)
        if not marker or marker["in"] == nil or marker["out"] == nil then
            error("时间线上没有有效的 In/Out 标记。")
        end
        return timelineStart + marker["in"], timelineStart + marker["out"]
    end
    return timelineStart, timelineEnd
end

local function get_enabled_audio_segments(timeline, trackIndex, rangeStart, rangeEnd)
    local items = timeline:GetItemListInTrack("audio", trackIndex) or {}
    local candidates = {}
    for _, item in ipairs(items) do
        local typeOk, itemType = pcall(function() return item:GetType() end)
        if not (typeOk and itemType == "transition") then
            local enabledOk, enabled = pcall(function() return item:GetClipEnabled() end)
            if not enabledOk or enabled == nil then
                error("Resolve 无法读取音频片段的启用状态；为避免处理静音片段，已取消导出。")
            end
            if enabled ~= false then
                local startOk, itemStart = pcall(function() return tonumber(item:GetStart()) end)
                local durationOk, itemDuration = pcall(function() return tonumber(item:GetDuration()) end)
                if not startOk or not durationOk or not itemStart or not itemDuration or itemDuration <= 0 then
                    error("Resolve 无法读取音频片段的位置或时长；为避免错位，已取消导出。")
                end
                local segmentStart = math.max(rangeStart, itemStart)
                local segmentEnd = math.min(rangeEnd, itemStart + itemDuration)
                segmentStart = math.floor(segmentStart + 0.5)
                segmentEnd = math.floor(segmentEnd + 0.5)
                if segmentEnd > segmentStart then
                    candidates[#candidates + 1] = { startFrame = segmentStart, endFrame = segmentEnd }
                end
            end
        end
    end
    table.sort(candidates, function(left, right) return left.startFrame < right.startFrame end)
    local segments = {}
    for _, candidate in ipairs(candidates) do
        local previous = segments[#segments]
        if previous and candidate.startFrame <= previous.endFrame then
            -- Adjacent/overlapping active clips render as one continuous segment,
            -- so a layered track is not duplicated when placed back.
            previous.endFrame = math.max(previous.endFrame, candidate.endFrame)
        else
            segments[#segments + 1] = candidate
        end
    end
    return segments
end

local function render_progress(project, renderId)
    local ok, status = pcall(function() return project:GetRenderJobStatus(renderId) end)
    if ok and type(status) == "table" then
        return tonumber(status["CompletionPercentage"]), status["JobStatus"]
    end
    return nil, nil
end

local function export_audio(requestId, payload)
    local project, timeline, frameRate, previousTimeline, projectId =
        get_context(payload.timelineId, payload.projectId)
    if project:IsRenderingInProgress() then error("Resolve 正在执行其他导出，请等它完成后再试。") end
    local selectedTrack = tonumber(payload.trackIndex)
    local trackCount = timeline:GetTrackCount("audio") or 0
    if not selectedTrack or selectedTrack < 1 or selectedTrack > trackCount then
        error("所选音轨已不存在，请重新连接并选择音轨。")
    end
    local markIn, markOut = get_export_range(timeline, payload)
    if not markIn or not markOut or markOut <= markIn then error("导出范围为空。") end

    local previousTracks = {}
    for index = 1, trackCount do
        local enabled = true
        pcall(function() enabled = timeline:GetIsTrackEnabled("audio", index) ~= false end)
        previousTracks[index] = enabled
    end

    local renderIds = {}
    local presetName = "DenoiseAssistantBackup_" .. tostring(os.time()) .. "_" .. requestId:sub(1, 8)
    local presetSaved = false
    local renderMutated = false
    local previousFormat = nil
    local previousMode = nil
    pcall(function() previousFormat = project:GetCurrentRenderFormatAndCodec() end)
    pcall(function() previousMode = project:GetCurrentRenderMode() end)
    pcall(function() presetSaved = project:SaveAsNewRenderPreset(presetName) == true end)

    local function restore()
        for index = 1, trackCount do
            if previousTracks[index] ~= nil then
                pcall(function() timeline:SetTrackEnable("audio", index, previousTracks[index]) end)
            end
        end
        for _, renderId in ipairs(renderIds) do
            pcall(function() project:DeleteRenderJob(renderId) end)
        end
        if presetSaved then
            local loaded = false
            pcall(function() loaded = project:LoadRenderPreset(presetName) == true end)
            pcall(function() project:DeleteRenderPreset(presetName) end)
            if not loaded and renderMutated then
                if type(previousFormat) == "table" and previousFormat.format and previousFormat.codec then
                    pcall(function() project:SetCurrentRenderFormatAndCodec(previousFormat.format, previousFormat.codec) end)
                end
                if previousMode ~= nil then pcall(function() project:SetCurrentRenderMode(previousMode) end) end
                pcall(function()
                    project:SetRenderSettings({ ExportVideo = true, ExportAudio = true,
                        IsExportVideo = true, IsExportAudio = true, SelectAllFrames = true })
                end)
            end
        elseif renderMutated then
            if type(previousFormat) == "table" and previousFormat.format and previousFormat.codec then
                pcall(function() project:SetCurrentRenderFormatAndCodec(previousFormat.format, previousFormat.codec) end)
            end
            if previousMode ~= nil then pcall(function() project:SetCurrentRenderMode(previousMode) end) end
            pcall(function()
                project:SetRenderSettings({ ExportVideo = true, ExportAudio = true,
                    IsExportVideo = true, IsExportAudio = true, SelectAllFrames = true })
            end)
        end
        if previousTimeline and previousTimeline:GetUniqueId() ~= timeline:GetUniqueId() then
            pcall(function() project:SetCurrentTimeline(previousTimeline) end)
        end
    end

    local ok, result = pcall(function()
        if not presetSaved then
            error("Resolve 无法备份当前导出预设；为保留你的导出设置，已取消操作。")
        end
        activate_timeline(project, timeline, previousTimeline)
        local segments = get_enabled_audio_segments(timeline, selectedTrack, markIn, markOut)
        if #segments == 0 then
            error("所选范围内没有启用的音频片段可供降噪。")
        end
        for index = 1, trackCount do
            timeline:SetTrackEnable("audio", index, index == selectedTrack)
        end

        resolve:OpenPage("deliver")
        renderMutated = true
        local loaded = false
        pcall(function() loaded = project:LoadRenderPreset("Audio Only") == true end)
        if not loaded then
            pcall(function() project:SetCurrentRenderFormatAndCodec("wav", "LinearPCM") end)
        end

        local outputDir = payload.outputDir
        local customName = payload.customName
        project:SetRenderSettings({
            TargetDir = outputDir,
            CustomName = customName,
            RenderMode = "Single clip",
            ExportVideo = false,
            ExportAudio = true,
            IsExportVideo = false,
            IsExportAudio = true,
            AudioBitDepth = 16,
            AudioSampleRate = 48000,
            SelectAllFrames = false,
            MarkIn = markIn,
            MarkOut = markOut,
        })
        local renderId = project:AddRenderJob()
        if not renderId then error("Resolve 未能创建音频导出任务。") end
        renderIds[#renderIds + 1] = renderId
        local started = project:StartRendering(renderId)
        if not started then
            wait_seconds(0.5)
            started = project:StartRendering(renderId)
        end
        if not started then error("Resolve 拒绝启动音频导出。") end

        local startedAt = os.time()
        local lastPercent = -1
        while project:IsRenderingInProgress() do
            if os.time() - startedAt > 21600 then error("时间线音频导出超过 6 小时，已停止等待。") end
            local percent, _status = render_progress(project, renderId)
            if percent and percent ~= lastPercent then
                lastPercent = percent
                write_progress(requestId, math.max(0, math.min(100, math.floor(percent))), "正在导出时间线音频")
            else
                write_progress(requestId, nil, "正在导出时间线音频")
            end
            beat()
            wait_seconds(0.25)
        end

        local outputPath = outputDir .. SEP .. customName .. ".wav"
        local fileReady = false
        for _ = 1, 40 do
            if file_exists(outputPath) then fileReady = true; break end
            wait_seconds(0.25)
        end
        if not fileReady then error("Resolve 导出结束，但没有找到生成的 WAV 文件。") end
        for index, segment in ipairs(segments) do
            segment.durationFrames = segment.endFrame - segment.startFrame
        end
        return { filePath = outputPath, clips = segments, markIn = markIn, markOut = markOut,
            frameRate = frameRate, trackIndex = selectedTrack,
            timelineId = timeline:GetUniqueId(), projectId = projectId }
    end)

    restore()
    if not ok then error(result) end
    return result
end

local function add_audio(requestId, payload)
    local project, timeline, frameRate, previousTimeline, projectId =
        get_context(payload.timelineId, payload.projectId)
    local ok, result = pcall(function()
        activate_timeline(project, timeline, previousTimeline)
        local mediaPool = project:GetMediaPool()
        local clips = payload.clips
        if type(clips) ~= "table" or #clips == 0 then error("没有可回填的降噪音频片段。") end
        local importErrors = {}
        local function take_imported_items(items, label)
            if type(items) == "table" and items[1] then return items[1] end
            local count = type(items) == "table" and #items or 0
            importErrors[#importErrors + 1] = label .. " 返回 " .. tostring(count) .. " 个素材"
            return nil
        end
        local function try_import(label, callback)
            local ok, items = pcall(callback)
            if not ok then
                importErrors[#importErrors + 1] = label .. " 错误：" .. tostring(items)
                return nil
            end
            return take_imported_items(items, label)
        end

        local timelineClips = {}
        for index, clip in ipairs(clips) do
            local filePath = clip.filePath
            local durationFrames = tonumber(clip.durationFrames)
            local recordFrame = tonumber(clip.recordFrame)
            if type(filePath) ~= "string" or not file_exists(filePath) then
                error("找不到第 " .. tostring(index) .. " 个已降噪的 WAV 文件。")
            end
            if not durationFrames or durationFrames < 1 or not recordFrame then
                error("第 " .. tostring(index) .. " 个降噪音频片段的位置或时长无效。")
            end
            local apiPath = filePath
            if package.config:sub(1, 1) == "\\" then
                apiPath = filePath:gsub("/", "\\")
            end
            local mediaItem = try_import("MediaPool 路径列表", function()
                return mediaPool:ImportMedia({ apiPath })
            end)
            if not mediaItem then
                mediaItem = try_import("MediaPool FilePath 列表", function()
                    return mediaPool:ImportMedia({ { FilePath = apiPath } })
                end)
            end
            if not mediaItem then
                local storageOk, storage = pcall(function() return resolve:GetMediaStorage() end)
                if storageOk and storage then
                    mediaItem = try_import("MediaStorage 路径列表", function()
                        return storage:AddItemListToMediaPool({ apiPath })
                    end)
                else
                    importErrors[#importErrors + 1] = "无法获取 Resolve MediaStorage"
                end
            end
            if not mediaItem then
                error("Resolve 无法导入第 " .. tostring(index) .. " 个降噪 WAV。文件存在；" ..
                    table.concat(importErrors, "；"))
            end
            timelineClips[#timelineClips + 1] = {
                mediaPoolItem = mediaItem,
                startFrame = 0,
                endFrame = durationFrames - 1,
                recordFrame = recordFrame,
            }
        end

        local trackType = payload.audioTrackType == "mono" and "mono" or "stereo"
        local sourceTrack = tonumber(payload.sourceTrackIndex) or 1
        local tracksBefore = timeline:GetTrackCount("audio") or 0
        local insertTrack = math.max(1, math.min(sourceTrack + 1, tracksBefore + 1))
        local addOk, addResult = pcall(function()
            return timeline:AddTrack("audio", { audioType = trackType, index = insertTrack })
        end)
        local tracksAfter = timeline:GetTrackCount("audio") or 0
        if (not addOk or addResult ~= true) and tracksAfter <= tracksBefore then
            -- Resolve versions before indexed AddTrack only support the audio subtype string.
            addOk, addResult = pcall(function() return timeline:AddTrack("audio", trackType) end)
            tracksAfter = timeline:GetTrackCount("audio") or 0
        end
        if tracksAfter <= tracksBefore then error("Resolve 无法创建新的音频轨道。") end
        local newTrack = insertTrack <= tracksBefore and insertTrack or tracksAfter
        local appendClips = {}
        for index, clip in ipairs(timelineClips) do
            appendClips[index] = {
                mediaPoolItem = clip.mediaPoolItem,
                startFrame = clip.startFrame,
                endFrame = clip.endFrame,
                recordFrame = clip.recordFrame,
                trackIndex = newTrack,
            }
        end
        local appendOk, appended = pcall(function() return mediaPool:AppendToTimeline(appendClips) end)
        local placedCount = 0
        if appendOk and type(appended) == "table" then
            for _, item in ipairs(appended) do
                local itemOk, itemStart = pcall(function() return item and item:GetStart() end)
                if itemOk and itemStart ~= nil then placedCount = placedCount + 1 end
            end
        end
        if placedCount ~= #timelineClips then
            pcall(function() timeline:DeleteTrack("audio", newTrack) end)
            error("Resolve 未能把所有降噪音频片段放回时间线。")
        end

        pcall(function() timeline:SetTrackName("audio", newTrack, "降噪音频") end)
        return { trackIndex = newTrack, clipCount = placedCount, frameRate = frameRate,
            sourceTrackIndex = sourceTrack, timelineId = timeline:GetUniqueId(), projectId = projectId }
    end)
    if previousTimeline and previousTimeline:GetUniqueId() ~= timeline:GetUniqueId() then
        pcall(function() project:SetCurrentTimeline(previousTimeline) end)
    end
    if not ok then error(result) end
    return result
end

local function dispatch(request)
    local payload = request.payload or {}
    if request.action == "GetTimelineInfo" then
        return get_timeline_info()
    elseif request.action == "ExportAudio" then
        return export_audio(request.id, payload)
    elseif request.action == "AddAudio" then
        return add_audio(request.id, payload)
    end
    error("不支持的 Resolve 请求：" .. tostring(request.action))
end

local function read_request()
    local source = read_text(REQUEST_FILE)
    if not source then return nil end
    local loader = loadstring or load
    if type(loader) ~= "function" then return nil end
    local ok, chunk = pcall(loader, source)
    if not ok or type(chunk) ~= "function" then return nil end
    local resultOk, request = pcall(chunk)
    if resultOk and type(request) == "table" and type(request.id) == "string" then
        return request
    end
    return nil
end

local owner = tostring({})
if not write_text(OWNER_FILE, owner) then
    write_text(SCRIPT_STATUS_FILE, "owner_write_failed|" .. tostring(os.time()))
    print("[降噪助手] 无法写入 Resolve 桥接邮箱。请先打开降噪助手，再重新运行此脚本。")
    error("降噪助手：Resolve 桥接邮箱写入失败。", 0)
end
if not write_text(HEARTBEAT_FILE, tostring(os.time())) then
    write_text(SCRIPT_STATUS_FILE, "heartbeat_write_failed|" .. tostring(os.time()))
    print("[降噪助手] 无法写入 Resolve 心跳文件。请检查本机应用数据目录权限。")
    error("降噪助手：心跳文件写入失败。", 0)
end
write_text(SCRIPT_STATUS_FILE, "running|" .. tostring(os.time()))
local previousRequest = read_request()
local lastRequestId = previousRequest and previousRequest.id or ""
print("[降噪助手] Resolve bridge started. Keep the desktop app open.")

while trim_line_ending(read_text(OWNER_FILE) or "") == owner do
    beat()
    local request = read_request()
    if request and request.id ~= lastRequestId then
        lastRequestId = request.id
        write_progress(request.id, nil, "Resolve 正在处理")
        local ok, result = pcall(dispatch, request)
        reply(request.id, ok, result)
        if ok then
            write_progress(request.id, 100, "Resolve 已完成")
        else
            write_progress(request.id, nil, "Resolve 操作失败")
            print("[降噪助手] " .. tostring(result))
        end
    end
    wait_seconds(0.25)
end

write_text(SCRIPT_STATUS_FILE, "stopped|" .. tostring(os.time()))
print("[降噪助手] Resolve bridge stopped.")

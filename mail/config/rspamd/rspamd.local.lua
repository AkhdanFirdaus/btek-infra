local lua_redis = require 'lua_redis'
local rspamd_util = require 'rspamd_util'
local redis_params = lua_redis.parse_redis_server('btek_outbound_limit')
assert(redis_params, 'BTEK submission limit requires Redis')
local script = lua_redis.load_redis_script_from_file('/etc/rspamd/btek-mail/sliding-window.lua', redis_params)

rspamd_config:register_symbol({
  name = 'BTEK_OUTBOUND_LIMIT',
  type = 'postfilter',
  priority = -100,
  flags = 'ignore_passthrough',
  callback = function(task)
    local user = task:get_user()
    if not user or user == '' then return end
    if string.lower(user):match('^app%-[a-z0-9-]+@') then
      local mime = task:get_from('mime') or {}
      local smtp = task:get_from('smtp') or {}
      local headers = task:get_header_full('From') or {}
      if #headers ~= 1 or #mime ~= 1 or #smtp ~= 1
        or string.lower(mime[1].addr or '') ~= string.lower(smtp[1].addr or '')
        or task:get_header('Sender') or task:get_header('Resent-From') or task:get_header('Resent-Sender') then
        task:set_pre_result('reject', 'Application header From must match its permitted envelope sender', 'btek_app_sender')
        return
      end
    end
    local action = task:get_metric_action()
    if action == 'reject' or action == 'soft reject' then return end
    local key = 'btek:submission:' .. string.lower(user)
    local function defer(message)
      task:set_pre_result('soft reject', message, 'btek_outbound_limit')
    end
    local scheduled = lua_redis.exec_redis_script(script,
      {task = task, is_write = true, key = key},
      function(err, result)
        if err or result == nil then
          defer('Submission policy temporarily unavailable; retry later')
        elseif tonumber(result) ~= 1 then
          defer('Account limit: 100 submissions per rolling 60 minutes; retry later')
        end
      end,
      {key}, {rspamd_util.random_hex(16)})
    if not scheduled then defer('Submission policy temporarily unavailable; retry later') end
  end,
})

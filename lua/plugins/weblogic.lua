-- WebLogic local para proyectos web de IntelliJ sin Maven ni Gradle: compilar,
-- redesplegar y depurar desde Neovim lo que el IDE hace con su run configuration.
-- El trabajo lo hace scripts/wls.py, que también se puede usar desde la terminal.

local script = vim.fn.stdpath("config") .. "/scripts/wls.py"
local debug_port = 8453

local function wls(command)
  return function()
    local root = vim.fs.root(0, ".idea") or vim.fn.getcwd()
    vim.cmd("botright 15new")
    vim.fn.jobstart({ script, command, root }, { term = true, env = { DEBUG_PORT = tostring(debug_port) } })
    vim.cmd("normal! G")
  end
end

local function attach()
  require("dap").run({
    type = "java",
    request = "attach",
    name = "WebLogic local",
    hostName = "127.0.0.1",
    port = debug_port,
  })
end

return {
  {
    "mfussenegger/nvim-jdtls",
    keys = {
      { "<leader>jws", wls("start"), desc = "WebLogic: arrancar (con depurador)", ft = "java" },
      { "<leader>jwx", wls("stop"), desc = "WebLogic: detener", ft = "java" },
      { "<leader>jwr", wls("restart"), desc = "WebLogic: reiniciar", ft = "java" },
      { "<leader>jwd", wls("deploy"), desc = "WebLogic: compilar y redesplegar", ft = "java" },
      { "<leader>jwl", wls("log"), desc = "WebLogic: ver salida del servidor", ft = "java" },
      { "<leader>jwa", attach, desc = "WebLogic: adjuntar depurador", ft = "java" },
    },
  },
  {
    "folke/which-key.nvim",
    opts = {
      spec = {
        { "<leader>jw", group = "weblogic", icon = "" },
      },
    },
  },
}

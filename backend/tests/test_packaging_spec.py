"""tsp.spec 打包不变量 — 运行时动态发现的模块必须随冻结产物发布 (issue #459)。

app/extensions/loader.py 用 importlib.import_module + pkgutil.iter_modules 在
运行时发现 app/custom/*, 两条链路对 PyInstaller 静态分析都不可见; tsp.spec
未声明时冻结产物里扩展静默消失(桌面版 AI 对话助手 405, 且无任何日志)。
锁定双声明契约: 
  - hiddenimports(collect_submodules) 进 PYZ —— 保 import_module 可导入; 
  - datas 落盘到 app/custom —— frozen 下 app.__path__ 解析到 _internal/app, 
    保 pkgutil.iter_modules 可枚举(与 fuyao 插件同一处理方式)。
"""

import re
from importlib import import_module
from pathlib import Path
from xml.etree import ElementTree

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
SPEC_TEXT = (REPO_ROOT / "packaging" / "tsp.spec").read_text(encoding="utf-8")
# 只断言代码行, 避免被注释里的字样误判为已声明
SPEC_CODE = "\n".join(
    line for line in SPEC_TEXT.splitlines() if not line.lstrip().startswith("#")
)


def test_spec_declares_custom_extensions():
    """app/custom/* 双声明: PYZ 可导入 + 磁盘可枚举, 缺一冻结后扩展静默消失。"""
    assert 'collect_submodules("app.custom")' in SPEC_CODE
    assert '"app/custom"' in SPEC_CODE


def test_spec_carries_strategy_prompts_as_files():
    assert '(str(ROOT / "backend" / "app" / "strategy" / "prompts"), "app/strategy/prompts")' in SPEC_CODE


def test_spec_declares_builtin_plugin_fuyao():
    """fuyao 插件双声明不被回归 (同类动态发现问题, 见 spec 内注释)。"""
    assert "app.plugins.fuyao.provider" in SPEC_CODE
    assert "app/plugins/fuyao" in SPEC_CODE


def test_spec_declares_builtin_plugin_tdx():
    """tdx 插件双声明不被回归 (与 fuyao 同一处理方式; probe 子进程入口也要可导入)。"""
    assert "app.plugins.tdxquant.provider" in SPEC_CODE
    assert "app.plugins.tdxquant.client" in SPEC_CODE
    assert "app.plugins.tdxquant.probe" in SPEC_CODE
    assert '"plugins" / "tdxquant" / "plugin.yaml"' in SPEC_CODE  # 源路径必须指向现存目录


def test_installer_launches_desktop_only_once():
    """重复 postinstall 条目会同时拉起两个桌面后端。"""
    text = (REPO_ROOT / "packaging" / "tsp.iss").read_text(encoding="utf-8")
    section = text.split("[Run]", 1)[1].split("[UninstallRun]", 1)[0]
    launches = [
        line for line in section.splitlines()
        if line.startswith("Filename:") and "{#MyAppExeName}" in line
    ]
    assert len(launches) == 1


def test_installer_deploys_dotnet_config_beside_executable():
    """.NET 只读取 EXE 同目录的配置，放进 _internal 无法解除组件来源限制。"""
    installer = REPO_ROOT / "packaging" / "tsp.iss"
    text = installer.read_text(encoding="utf-8")
    exe_name = re.search(r'#define MyAppExeName\s+"([^"]+)"', text)
    assert exe_name is not None
    config_name = f"{exe_name.group(1)}.config"
    section = text.split("[Files]", 1)[1].split("[Icons]", 1)[0]
    entries = [
        line for line in section.splitlines()
        if line.startswith(f'Source: "{config_name}";')
    ]
    assert len(entries) == 1, "Windows 安装包必须显式携带 EXE 配置文件"
    assert 'DestDir: "{app}";' in entries[0]
    assert "ignoreversion" in entries[0]

    config = ElementTree.parse(installer.parent / config_name)
    assert config.getroot().tag == "configuration"
    setting = config.find("./runtime/loadFromRemoteSources")
    assert setting is not None
    assert setting.get("enabled") == "true"


def test_spec_declares_builtin_gxquotes():
    assert "app/plugins/gxquotes" in SPEC_CODE
    for module in ("gateway", "client", "provider", "boards", "normalize", "universe"):
        assert f"app.plugins.gxquotes.{module}" in SPEC_CODE


def test_open_data_plugins_in_desktop_and_server_distributions():
    for name in ("akshare", "baostock"):
        assert f"app/plugins/{name}" in SPEC_CODE
        assert f"app.plugins.{name}.provider" in SPEC_CODE
        assert f'"{name}"' in SPEC_CODE
    assert '"py_mini_racer"' in SPEC_CODE and '"mini-racer"' in SPEC_CODE
    assert '"app.plugins.sdk_worker"' in SPEC_CODE
    assert '"app.plugins.akshare.news"' in SPEC_CODE
    assert "tiers.yaml" not in SPEC_CODE
    dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "ARG BACKEND_EXTRAS=open-data" in dockerfile
    assert '"run", "--no-sync"' in dockerfile
    release = (REPO_ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    assert "--extra desktop --extra open-data --extra legacy-cpu" in release


def test_replacement_sources_are_checked_in_distribution():
    installer = (REPO_ROOT / "packaging/tsp.iss").read_text(encoding="utf-8")
    cleanup = installer.split("[InstallDelete]", 1)[1].split("[Files]", 1)[0]
    assert r"{app}\_internal\tickflow-*.dist-info" in cleanup
    assert r"{app}\_internal\tiers.yaml" in cleanup
    assert r"{app}\data" not in cleanup
    release = (REPO_ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    assert 'subprocess.run([executable, "--check-market-sources"]' in release
    docker = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert ".venv/bin/python -m app.market_install_check" in docker



def test_spec_carries_ifind_manifest_and_its_dynamic_entry():
    relative = Path("app/plugins/ifind")
    manifest_path = Path("backend") / relative / "plugin.yaml"
    manifest = yaml.safe_load((REPO_ROOT / manifest_path).read_text(encoding="utf-8"))
    source = " / ".join(f'"{part}"' for part in manifest_path.parts)
    assert f'(str(ROOT / {source}), "{relative.as_posix()}")' in SPEC_CODE
    module, entry = manifest["entry"].split(":")
    assert f'"{module}"' in SPEC_CODE
    assert callable(getattr(import_module(module), entry))

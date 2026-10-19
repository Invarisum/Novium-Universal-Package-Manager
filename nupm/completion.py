"""Shell completion script generation for NUPM (bash / zsh / PowerShell).

The scripts are generated from the live argparse parser, so they can never drift
from the actual command surface: add a subcommand or flag and the completions
pick it up automatically via ``nupm completion <shell>``.
"""
from __future__ import annotations

import argparse

SUPPORTED_SHELLS = ("bash", "zsh", "powershell")


def _subparsers(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return dict(action.choices.items())
    return {}


def _subcommand_options(parser: argparse.ArgumentParser) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for name, sub in _subparsers(parser).items():
        opts = sorted({s for action in sub._actions
                       for s in action.option_strings} | {"--help"})
        out[name] = opts
    return out


def _bash(parser: argparse.ArgumentParser, prog: str) -> str:
    opts = _subcommand_options(parser)
    commands = " ".join(sorted(opts))
    cases = "\n".join(
        f'        {name}) opts="{ " ".join(o) }";;'
        for name, o in sorted(opts.items())
    )
    return f"""# bash completion for {prog} - eval "$({prog} completion bash)"
_{prog}_completions() {{
    local cur sub opts
    cur="${{COMP_WORDS[COMP_CWORD]}}"
    if [ "$COMP_CWORD" -eq 1 ]; then
        COMPREPLY=( $(compgen -W "{commands} --registry --version --help" -- "$cur") )
        return 0
    fi
    sub="${{COMP_WORDS[1]}}"
    case "$sub" in
{cases}
        *) opts="--help";;
    esac
    COMPREPLY=( $(compgen -W "$opts" -- "$cur") )
}}
complete -F _{prog}_completions {prog}
"""


def _zsh(parser: argparse.ArgumentParser, prog: str) -> str:
    opts = _subcommand_options(parser)
    commands = " ".join(sorted(opts))
    cases = "\n".join(
        f'        {name}) compadd -- { " ".join(o) };;'
        for name, o in sorted(opts.items())
    )
    return f"""#compdef {prog}
# zsh completion for {prog} - eval "$({prog} completion zsh)"
_{prog}() {{
    local -a commands
    commands=({commands})
    if (( CURRENT == 2 )); then
        compadd -- $commands
        return
    fi
    case "$words[2]" in
{cases}
        *) compadd -- --help;;
    esac
}}
compdef _{prog} {prog}
"""


def _powershell(parser: argparse.ArgumentParser, prog: str) -> str:
    opts = _subcommand_options(parser)
    commands = ", ".join(f"'{c}'" for c in sorted(opts))
    table = "\n".join(
        "        '{name}' = @({opts})".format(
            name=name, opts=", ".join(f"'{o}'" for o in o))
        for name, o in sorted(opts.items())
    )
    return f"""# PowerShell completion for {prog} - {prog} completion powershell | Out-String | Invoke-Expression
Register-ArgumentCompleter -Native -CommandName {prog} -ScriptBlock {{
    param($wordToComplete, $commandAst, $cursorPosition)
    $commands = @({commands})
    $options = @{{
{table}
    }}
    $tokens = @($commandAst.CommandElements | ForEach-Object {{ $_.ToString() }})
    if ($tokens.Count -le 1) {{
        $candidates = $commands
    }} elseif ($options.ContainsKey($tokens[1])) {{
        $candidates = $options[$tokens[1]]
    }} else {{
        $candidates = @()
    }}
    $candidates | Where-Object {{ $_ -like "$wordToComplete*" }} | ForEach-Object {{
        [System.Management.Automation.CompletionResult]::new($_, $_, 'ParameterValue', $_)
    }}
}}
"""


def render(shell: str, parser: argparse.ArgumentParser, prog: str = "nupm") -> str:
    """Return a completion script for ``shell`` generated from ``parser``."""
    key = shell.strip().lower()
    if key == "bash":
        return _bash(parser, prog)
    if key == "zsh":
        return _zsh(parser, prog)
    if key in ("powershell", "pwsh"):
        return _powershell(parser, prog)
    raise ValueError(f"unsupported shell: {shell!r} (use bash, zsh or powershell)")

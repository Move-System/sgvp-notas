#!/usr/bin/env python3
"""Rascunho da edição nova das notas a partir do release publicado em sgvp-online/sgvp-backend-api.

Chamado pelo workflow rascunho-notas.yml (repository_dispatch "release-publicado"). Lê o payload
(repo, tag, cards), acumula em .release-pendente.json na branch de rascunho e reescreve o artigo
da edição no topo do index.html. Painel + Serviço da mesma semana viram UMA edição.

A prosa sai do Claude quando há ANTHROPIC_API_KEY, seguindo as convenções do README; sem a chave,
sai um esqueleto com os títulos dos cards, marcado para reescrever. Sempre vai por PR: a página é
pública e o texto passa por revisão humana antes do merge (nome de câmara, por exemplo).
"""
import datetime as dt
import html
import json
import os
import re
import sys
import urllib.request

INDEX = "index.html"
PENDENTE = ".release-pendente.json"
MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto",
         "setembro", "outubro", "novembro", "dezembro"]
GRUPOS = [("Novidades", "g-novo"), ("Melhorias", "g-melhoria"), ("Correções", "g-correcao")]


def hoje():
    d = dt.date.today()
    return d, f"{d.day} de {MESES[d.month - 1]} de {d.year}", f"{d.day} {MESES[d.month - 1][:3]} {d.year}"


def carregar_pendente(payload):
    estado = {"painel": None, "servico": None, "cards": {}}
    if os.path.exists(PENDENTE):
        estado = json.load(open(PENDENTE, encoding="utf-8"))
    chave = "painel" if payload["repo"].endswith("sgvp-online") else "servico"
    estado[chave] = payload["tag"]
    for c in payload.get("cards", []):
        estado["cards"][str(c["id"])] = c
    json.dump(estado, open(PENDENTE, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    return estado


def ident(estado):
    if estado["painel"]:
        n = estado["painel"].lstrip("v")
        return f"v{n.replace('.', '-')}", "Versão", n
    n = estado["servico"].lstrip("v")
    return f"servico-{n.replace('.', '-')}", "Serviço", n


def grupos_esqueleto(cards):
    """Sem IA: Bug -> Correções, Story -> Novidades, resto -> Melhorias. Texto = título do card."""
    destino = {"Bug": "Correções", "Story": "Novidades"}
    g = {nome: [] for nome, _ in GRUPOS}
    for c in cards:
        titulo = re.sub(r"^(Part \d+ - )?[^-]{2,40} - ", "", c["title"])  # tira "Câmara - " do título
        g[destino.get(c["type"], "Melhorias")].append({"area": "A revisar", "texto": f"[REESCREVER] {titulo}"})
    return g


def grupos_claude(cards, exemplo_html, regras):
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        return None
    prompt = (
        "Você escreve as notas de versão públicas do SGVP para as câmaras municipais.\n\n"
        f"Regras do repositório:\n{regras}\n\n"
        f"Exemplo de edição publicada (HTML):\n{exemplo_html}\n\n"
        "Cards desta edição (JSON):\n" + json.dumps(cards, ensure_ascii=False) + "\n\n"
        "Devolva SÓ um JSON: {\"Novidades\":[{\"area\":..,\"texto\":..}],\"Melhorias\":[..],\"Correções\":[..]}. "
        "Um item por mudança perceptível pela câmara; cards puramente técnicos podem ser fundidos ou omitidos. "
        "Áreas curtas como no exemplo (Condução da sessão, Tribuna, Documentos, Segurança...). "
        "Nunca cite nome de câmara, número de card ou detalhe técnico."
    )
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages",
        data=json.dumps({"model": os.environ.get("CLAUDE_MODEL", "claude-sonnet-5-5"), "max_tokens": 4000,
                         "messages": [{"role": "user", "content": prompt}]}).encode(),
        headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    try:
        txt = json.load(urllib.request.urlopen(req, timeout=120))["content"][0]["text"]
        return json.loads(txt[txt.index("{"): txt.rindex("}") + 1])
    except Exception as e:  # rascunho nunca falha por causa da IA
        print(f"Claude indisponível ({e}); usando esqueleto.", file=sys.stderr)
        return None


def artigo(estado, grupos, data_longa):
    aid, rotulo, num = ident(estado)
    total = sum(len(v) for v in grupos.values())
    out = [f'      <article class="release" id="{aid}">',
           '        <header class="release-head">', '          <p class="eyebrow">',
           '            <span class="selo">Versão vigente</span>', f'            <span>{data_longa}</span>',
           '          </p>', f'          <h2 class="versao">{rotulo} <span class="num">{num}</span></h2>',
           '          <dl class="ficha">',
           f'            <div><dt>Painel</dt><dd>{estado["painel"] or "—"}</dd></div>',
           f'            <div><dt>Serviço</dt><dd>{estado["servico"] or "—"}</dd></div>',
           f'            <div><dt>Itens</dt><dd>{total}</dd></div>', '          </dl>', '        </header>', '']
    for nome, classe in GRUPOS:
        itens = grupos.get(nome) or []
        if not itens:
            continue
        out += [f'        <section class="grupo {classe}">', '          <div class="grupo-titulo">',
                f'            <h3>{nome}</h3><span class="linha"></span><span class="conta">{len(itens)}</span>',
                '          </div>', '']
        areas = {}
        for it in itens:
            areas.setdefault(it["area"], []).append(it["texto"])
        for area, textos in areas.items():
            out += ['          <div class="area">', f'            <h4>{html.escape(area)}</h4>', '            <ul>']
            out += [f'              <li>{html.escape(t)}</li>' for t in textos]
            out += ['            </ul>', '          </div>', '']
        out += ['        </section>', '']
    out += ['      </article>', '', '']
    return aid, rotulo, num, "\n".join(out)


def aplicar(index, estado, grupos):
    _, data_longa, data_curta = hoje()
    aid, rotulo, num, novo = artigo(estado, grupos, data_longa)
    # Rerrodada (o par chegou depois): tira a edição anterior deste mesmo rascunho.
    for velho in {aid, f"servico-{(estado['servico'] or '').lstrip('v').replace('.', '-')}"}:
        index, n = re.subn(rf'      <article class="release" id="{re.escape(velho)}">.*?</article>\n\n\n?', "", index, flags=re.S)
        if n:
            index = re.sub(rf'        <li>\n          <a href="#{re.escape(velho)}"[^>]*>.*?</li>\n', "", index, count=1, flags=re.S)
            index = re.sub(r"(\d+) edições publicadas", lambda m: f"{int(m.group(1)) - 1} edições publicadas", index)
    index = index.replace('            <span class="selo">Versão vigente</span>\n', "", 1)
    index = index.replace(' aria-current="true"', "", 1)
    pos = index.index('      <article class="release"')
    index = index[:pos] + novo + index[pos:]
    v = f"V. {num}" if rotulo == "Versão" else f"Serviço {num}"
    nav = (f'        <li>\n          <a href="#{aid}" aria-current="true">\n            <span class="v">{v}</span>\n'
           f'            <span class="d">{data_curta}</span>\n          </a>\n        </li>\n')
    m = re.search(r'<nav class="indice"[^>]*>\s*<h2>Edições</h2>\s*<ol>\n', index)
    index = index[:m.end()] + nav + index[m.end():]
    index = re.sub(r"(\d+) edições publicadas", lambda m: f"{int(m.group(1)) + 1} edições publicadas", index)
    index = re.sub(r"Atualizado em [^<]+", f"Atualizado em {data_longa}", index, count=1)
    return index, rotulo, num


def main():
    payload = json.loads(os.environ["PAYLOAD"])
    if isinstance(payload.get("cards"), str):
        payload["cards"] = json.loads(payload["cards"])
    estado = carregar_pendente(payload)
    index = open(INDEX, encoding="utf-8").read()
    exemplo = re.search(r'      <article class="release".*?</article>', index, re.S).group(0)
    regras = open("README.md", encoding="utf-8").read()
    cards = list(estado["cards"].values())
    grupos = grupos_claude(cards, exemplo, regras) or grupos_esqueleto(cards)
    index, rotulo, num = aplicar(index, estado, grupos)
    open(INDEX, "w", encoding="utf-8").write(index)
    with open(os.environ.get("GITHUB_OUTPUT", "/dev/null"), "a") as f:
        f.write(f"titulo=Feat(Notas): {'versao' if rotulo == 'Versão' else 'versao de servico'} {num}\n")
        f.write(f"ia={'sim' if os.environ.get('ANTHROPIC_API_KEY') else 'nao'}\n")


if __name__ == "__main__":
    main()

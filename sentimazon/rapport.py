"""Rapport HTML autonome d'une catégorie, calculé depuis l'entrepôt (mêmes tables et vues que Tableau).

Utilisation :
    python -m sentimazon.rapport                                    # catégories de la configuration
    python -m sentimazon.rapport --categorie Gift_Cards --note "Essai sur 50 000 avis"
"""
from __future__ import annotations

import argparse
import logging
from html import escape
from pathlib import Path

from .config import Config, ConfigError, charger_config
from .load import LoadError, ouvrir_entrepot

log = logging.getLogger("sentimazon")
ESPACE = " "  # espace fine insécable
SENTIMENTS = [("nb_positifs", "pos", "positif"), ("nb_neutres", "neu", "neutre"), ("nb_negatifs", "neg", "négatif")]
MOIS_AFFICHES = 36


# --- Lecture de l'entrepôt ----------------------------------------------------------------------------

def lire_donnees(entrepot, categorie: str) -> dict:
    def lire(sql: str) -> list[dict]:
        return entrepot.lire(sql.format(p=entrepot.parametre), (categorie,))

    synthese = lire("SELECT * FROM v_synthese_categories WHERE categorie = {p}")
    if not synthese:
        raise LoadError(f"aucun avis dans l'entrepôt pour {categorie}")
    return {
        "categorie": categorie,
        "synthese": synthese[0],
        "recommandes": lire("SELECT r.*, p.nb_positifs, p.nb_neutres, p.nb_negatifs FROM v_produits_recommandes r "
                            "JOIN agg_produits p ON p.categorie = r.categorie AND p.produit_id = r.produit_id "
                            "WHERE r.categorie = {p} ORDER BY r.rang LIMIT 10"),
        "a_surveiller": lire("SELECT * FROM agg_produits WHERE categorie = {p} AND nb_avis >= 10 AND note_lissee < 4 "
                             "ORDER BY note_lissee, produit_id LIMIT 10"),
        "mensuel": lire(f"SELECT * FROM agg_mensuel WHERE categorie = {{p}} ORDER BY mois DESC LIMIT {MOIS_AFFICHES}")[::-1],
        "mots": lire("SELECT * FROM agg_mots_cles WHERE categorie = {p} ORDER BY sentiment, rang"),
        "mots_produits": lire("SELECT m.*, p.produit, p.nb_avis AS avis_produit FROM agg_mots_cles_produits m "
                              "JOIN agg_produits p ON p.categorie = m.categorie AND p.produit_id = m.produit_id "
                              "WHERE m.categorie = {p} ORDER BY avis_produit DESC, m.produit_id, m.sentiment, m.rang"),
        "croisement": lire("SELECT * FROM agg_note_sentiment WHERE categorie = {p}"),
        "suggestions": lire("SELECT * FROM v_suggestions WHERE categorie = {p} "
                            "ORDER BY lift DESC, clients_communs DESC, produit_id LIMIT 10"),
    }


# --- Mise en forme --------------------------------------------------------------------------------------

def nombre(x, decimales: int = 0) -> str:
    if x is None:
        return "n.d."
    return f"{x:,.{decimales}f}".replace(",", ESPACE).replace(".", ",")


def pourcent(x, decimales: int = 0) -> str:
    return "n.d." if x is None else nombre(100 * x, decimales) + " %"


def _e(x) -> str:
    return escape("n.d." if x is None else str(x))


def _court(texte: str, maximum: int) -> str:
    return texte if len(texte) <= maximum else texte[:maximum - 1].rstrip() + "…"


def tableau(entetes: list[str], lignes: list[list[str]], gauche: int = 1) -> str:
    """Les `gauche` premières colonnes sont du texte, les autres des nombres alignés à droite."""
    def rangee(cellules, balise):
        return "<tr>" + "".join(f"<{balise}{'' if i < gauche else ' class=n'}>{_e(c)}</{balise}>"
                                for i, c in enumerate(cellules)) + "</tr>"
    return (f"<div class=defile><table><thead>{rangee(entetes, 'th')}</thead>"
            f"<tbody>{''.join(rangee(l, 'td') for l in lignes)}</tbody></table></div>")


def _details(contenu: str) -> str:
    return f"<details><summary>Voir les données</summary>{contenu}</details>"


LEGENDE = "<p class=legende>" + "".join(f'<span><i class="{c}"></i>{nom}</span>' for _, c, nom in SENTIMENTS) + "</p>"


def _parts(ligne: dict) -> list[tuple[str, str, int, float]]:
    """(classe, nom, nombre, part) ; les avis sans texte n'ont pas de sentiment et sont exclus du total."""
    total = sum(ligne[c] for c, *_ in SENTIMENTS) or 1
    return [(classe, nom, ligne[c], ligne[c] / total) for c, classe, nom in SENTIMENTS]


def evolution(mensuel: list[dict]) -> str:
    """Répartition des sentiments mois par mois (barres empilées à 100 %)."""
    x0, y0, large, haut = 48, 8, 760, 200
    pas = large / len(mensuel)
    trait = max(min(pas - 2, 24), 2)
    svg = [f'<svg viewBox="0 0 {x0 + large + 6} {y0 + haut + 26}" role="img" aria-label="Sentiment des avis par mois">']
    for g in (0, 25, 50, 75, 100):
        y = y0 + haut * (1 - g / 100)
        svg.append(f'<line class="{"axe" if g == 0 else "grille"}" x1="{x0}" x2="{x0 + large}" y1="{y}" y2="{y}"/>'
                   f'<text x="{x0 - 8}" y="{y + 4}" text-anchor="end">{g} %</text>')
    for i, m in enumerate(mensuel):
        x, bas, parts = x0 + i * pas + (pas - trait) / 2, y0 + haut, _parts(m)
        bulle = f'{m["mois"]:%m/%Y} - {nombre(m["nb_avis"])} avis : ' + ", ".join(f"{pourcent(p)} {nom}" for _, nom, _, p in parts)
        svg.append(f'<g data-t="{_e(bulle)}"><rect class=cible x="{x0 + i * pas:.1f}" y="{y0}" width="{pas:.1f}" height="{haut}"/>')
        for classe, _, _, part in parts:
            h = part * haut
            if h > 0:  # 2 px de fond entre deux segments
                svg.append(f'<rect class="{classe}" x="{x:.1f}" y="{bas - h:.1f}" width="{trait:.1f}" height="{max(h - 2, 0.5):.1f}"/>')
            bas -= h
        svg.append("</g>")
        if i % max(len(mensuel) // 8, 1) == 0:
            svg.append(f'<text x="{x + trait / 2:.1f}" y="{y0 + haut + 18}" text-anchor="middle">{m["mois"]:%m/%y}</text>')
    table = tableau(["Mois", "Avis", "Note moyenne", "Positifs", "Neutres", "Négatifs"],
                    [[f'{m["mois"]:%m/%Y}', nombre(m["nb_avis"]), nombre(m["note_moyenne"], 2), nombre(m["nb_positifs"]),
                      nombre(m["nb_neutres"]), nombre(m["nb_negatifs"])] for m in mensuel])
    return LEGENDE + "<div class=defile>" + "".join(svg) + "</svg></div>" + _details(table)


def classement(produits: list[dict]) -> str:
    """Une barre de sentiments par produit, avec sa note lissée et son nombre d'avis."""
    if not produits:
        return "<p class=sous>Aucun produit dans ce cas.</p>"
    pas, x0, large = 32, 230, 300
    svg = [f'<svg viewBox="0 0 {x0 + large + 150} {len(produits) * pas + 20}" role="img" aria-label="Sentiment par produit">',
           f'<text x="{x0 + large + 14}" y="12">note lissée - avis</text>']
    for i, p in enumerate(produits):
        y, x, parts = i * pas + 22, float(x0), _parts(p)
        detail = ", ".join(f"{pourcent(part)} {nom}" for _, nom, _, part in parts)
        svg.append(f'<g data-t="{_e(p["produit"])} - {_e(detail)}"><rect class=cible x="0" y="{y - 4}" width="{x0 + large + 150}" '
                   f'height="{pas}"/><text class=fort x="{x0 - 10}" y="{y + 14}" text-anchor="end">{_e(_court(p["produit"], 32))}</text>')
        for classe, _, _, part in parts:
            if part > 0:
                svg.append(f'<rect class="{classe}" x="{x:.1f}" y="{y}" width="{max(part * large - 2, 0.5):.1f}" height="20"/>')
            x += part * large
        svg.append(f'<text x="{x0 + large + 14}" y="{y + 14}"><tspan class=fort>{nombre(p["note_lissee"], 2)}</tspan>'
                   f' - {nombre(p["nb_avis"])}</text></g>')
    table = tableau(["Produit", "Marque", "Prix ($)", "Avis", "Note moyenne", "Note lissée", "Positifs", "Négatifs"],
                    [[p["produit"], p["marque"], nombre(p["prix"], 2), nombre(p["nb_avis"]), nombre(p["note_moyenne"], 2),
                      nombre(p["note_lissee"], 2), nombre(p["nb_positifs"]), nombre(p["nb_negatifs"])] for p in produits], gauche=2)
    return LEGENDE + "<div class=defile>" + "".join(svg) + "</svg></div>" + _details(table)


def selection_mots(mots: list[dict], sentiment: str, maximum: int = 12) -> list[dict]:
    """Premiers mots du classement, sans répéter "recommend" après "highly recommend"."""
    choisis, vus = [], set()
    candidats = [m for m in mots if m["sentiment"] == sentiment]
    for m in candidats:
        jetons = set(m["mot"].split())
        if len(jetons) == 1:
            # à fréquence égale, l'expression de deux mots est plus parlante que le mot seul
            paire = next((c for c in candidats if jetons < set(c["mot"].split()) and c["nb_avis"] >= 0.8 * m["nb_avis"]), None)
            m = paire or m
            jetons = set(m["mot"].split())
        if not jetons & vus:
            choisis.append(m)
            vus |= jetons
        if len(choisis) == maximum:
            break
    return choisis


def barres_mots(mots: list[dict], classe: str) -> str:
    if not mots:
        return "<p class=sous>Pas assez d'avis pour dégager des mots récurrents.</p>"
    maxi = max(m["part_avis"] for m in mots)
    pas, x0, large = 26, 150, 200
    svg = [f'<svg viewBox="0 0 {x0 + large + 60} {len(mots) * pas + 4}" role="img" aria-label="Mots-clés">']
    for i, m in enumerate(mots):
        y, l = i * pas + 3, max(m["part_avis"] / maxi * large, 4)
        bulle = f'"{m["mot"]}" - {nombre(m["nb_avis"])} avis, {nombre(m["specificite"], 1)} fois plus fréquent que dans les autres avis'
        svg.append(f'<g data-t="{_e(bulle)}"><rect class=cible x="0" y="{y - 3}" width="{x0 + large + 60}" height="{pas}"/>'
                   f'<text class=fort x="{x0 - 8}" y="{y + 14}" text-anchor="end">{_e(_court(m["mot"], 22))}</text>'
                   f'<path class="{classe}" d="M{x0},{y} h{l - 4:.1f} q4,0 4,4 v12 q0,4 -4,4 h-{l - 4:.1f} z"/>'
                   f'<text x="{x0 + l + 6:.1f}" y="{y + 14}">{pourcent(m["part_avis"], 1)}</text></g>')
    return "".join(svg) + "</svg>"


def qualites_defauts(mots_produits: list[dict], maximum: int = 10) -> str:
    lignes: dict[str, dict] = {}
    for m in mots_produits:
        l = lignes.setdefault(m["produit_id"], {"produit": m["produit"], "avis": m["avis_produit"], "positif": [], "negatif": []})
        l[m["sentiment"]].append(m)
    return tableau(["Produit", "Appréciés", "Critiqués", "Avis"],
                   [[l["produit"] and _court(l["produit"], 60),
                     *[", ".join(m["mot"] for m in selection_mots(l[s], s, 4)) or "-" for s in ("positif", "negatif")],
                     nombre(l["avis"])] for l in list(lignes.values())[:maximum]], gauche=3)


def matrice(croisement: list[dict]) -> str:
    """Part de chaque sentiment pour une note donnée : la diagonale mesure la fiabilité de l'analyse."""
    valeurs = {(c["note"], c["sentiment"]): c["nb_avis"] for c in croisement}
    lignes = []
    for note in range(5, 0, -1):
        total = sum(v for (n, _), v in valeurs.items() if n == note)
        lignes.append([f"{note} étoile{'s' if note > 1 else ''}", nombre(total),
                       *[pourcent(valeurs.get((note, s), 0) / total if total else None) for s in ("positif", "neutre", "negatif")]])
    return tableau(["Note du client", "Avis", "Texte positif", "Texte neutre", "Texte négatif"], lignes)


def constats(d: dict) -> list[str]:
    """Phrases de synthèse calculées à partir des données."""
    s, phrases = d["synthese"], []
    phrases.append(f'{pourcent(s["part_positifs"])} des textes sont positifs et {pourcent(s["part_negatifs"])} négatifs ; '
                   f'le sentiment du texte confirme la note dans {pourcent(s["taux_accord"])} des cas.')
    if d["recommandes"]:
        p = d["recommandes"][0]
        phrases.append(f'Produit le plus recommandé : {p["produit"]}, {nombre(p["note_moyenne"], 2)} sur 5 pour {nombre(p["nb_avis"])} avis.')
    defauts = [m["mot"] for m in selection_mots(d["mots"], "negatif", 3)]
    if defauts:
        phrases.append("Termes les plus typiques des avis mécontents : " + ", ".join(defauts) + ".")
    if len(d["mensuel"]) >= 12:
        def part(mois):
            return sum(m["nb_negatifs"] for m in mois) / (sum(m["nb_avis"] for m in mois) or 1)
        recent, avant = part(d["mensuel"][-6:]), part(d["mensuel"][-12:-6])
        phrases.append(f"Avis négatifs : {pourcent(recent, 1)} sur les six derniers mois, contre {pourcent(avant, 1)} sur les six précédents.")
    return phrases


STYLE = """
:root{color-scheme:light;--page:#f9f9f9;--surface:#fff;--encre:#191919;--encre2:#666;--grille:#e7e7e7;--axe:#c2c2c2;
--bord:rgba(11,11,11,.1);--pos:#257de0;--neu:#c2c2c2;--neg:#dc3c3d}
@media (prefers-color-scheme:dark){:root{color-scheme:dark;--page:#0b0b0b;--surface:#191919;--encre:#efefef;--encre2:#9c9c9c;
--grille:#303030;--axe:#474747;--bord:rgba(255,255,255,.1);--pos:#338ced;--neu:#5a5a5a;--neg:#e25a5a}}
*{box-sizing:border-box}body{margin:0;background:var(--page);color:var(--encre);font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:1080px;margin:auto;padding:32px 20px 48px}h1{font-size:28px;margin:0}h2{font-size:17px;margin:0 0 2px}
.sous{color:var(--encre2);margin:0 0 14px}header .sous{margin-bottom:20px}
section,.tuile{background:var(--surface);border:1px solid var(--bord);border-radius:10px;padding:18px 20px;min-width:0}
section{margin-top:16px}.tuiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px}
.tuile b{display:block;font-size:24px;font-weight:600}.tuile span{color:var(--encre2);font-size:13px}
.duo{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(420px,100%),1fr));gap:0 16px}
svg{display:block;width:100%;height:auto}svg text{font-size:12px;fill:var(--encre2);font-variant-numeric:tabular-nums}
svg .fort{fill:var(--encre)}.grille{stroke:var(--grille)}.axe{stroke:var(--axe)}.cible{fill:transparent}
.pos{fill:var(--pos);background:var(--pos)}.neu{fill:var(--neu);background:var(--neu)}.neg{fill:var(--neg);background:var(--neg)}
g[data-t]:hover>:is(.pos,.neu,.neg){opacity:.8}
.legende{display:flex;gap:16px;font-size:13px;color:var(--encre2);margin:0 0 10px}.legende i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:6px}
.defile{overflow-x:auto}.defile svg{min-width:620px}table{border-collapse:collapse;width:100%;font-size:13.5px}
th,td{text-align:left;padding:6px 10px;border-bottom:1px solid var(--grille)}th{color:var(--encre2);font-weight:500}
.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}details{margin-top:12px}
summary{cursor:pointer;color:var(--encre2);font-size:13px}ul{margin:0;padding-left:18px}footer{color:var(--encre2);font-size:13px;margin-top:20px}
#bulle{position:fixed;pointer-events:none;background:var(--encre);color:var(--surface);padding:5px 9px;border-radius:6px;font-size:13px;opacity:0;max-width:300px}
"""

SCRIPT = """
const b=document.getElementById('bulle');
document.addEventListener('pointermove',e=>{const c=e.target.closest('[data-t]');if(!c){b.style.opacity=0;return}
b.textContent=c.dataset.t;b.style.opacity=1;
b.style.left=Math.max(8,Math.min(e.clientX+14,innerWidth-b.offsetWidth-8))+'px';
b.style.top=(e.clientY+b.offsetHeight+24>innerHeight?e.clientY-b.offsetHeight-12:e.clientY+16)+'px'});
"""


def construire(d: dict, note: str = "") -> str:
    s, titre = d["synthese"], f"Avis clients - {d['categorie'].replace('_', ' ')}"
    periode = f'Avis publiés du {s["premier_avis"]:%d/%m/%Y} au {s["dernier_avis"]:%d/%m/%Y}.'
    tuiles = [(nombre(s["nb_avis"]), "avis analysés"), (nombre(s["nb_produits"]), "produits"),
              (nombre(s["nb_clients"]), "clients"), (nombre(s["note_moyenne"], 2) + " / 5", "note moyenne"),
              (pourcent(s["part_positifs"]), "textes positifs"), (pourcent(s["part_negatifs"]), "textes négatifs")]
    suggestions = tableau(["Client satisfait de", "Suggérer", "Clients en commun", "Lift"],
                          [[_court(x["produit"], 60), _court(x["suggestion"], 60), nombre(x["clients_communs"]), nombre(x["lift"], 2)]
                           for x in d["suggestions"]], gauche=2) if d["suggestions"] else "<p>Pas assez de clients en commun.</p>"
    return f"""<!DOCTYPE html>
<html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_e(titre)}</title><style>{STYLE}</style></head><body><main>
<header><h1>{_e(titre)}</h1><p class=sous>{_e(periode)} {_e(note or "Source : Amazon Reviews 2023 (McAuley Lab).")}</p></header>
<div class=tuiles>{"".join(f"<div class=tuile><b>{_e(v)}</b><span>{_e(l)}</span></div>" for v, l in tuiles)}</div>
<section><h2>À retenir</h2><ul>{"".join(f"<li>{_e(c)}</li>" for c in constats(d))}</ul></section>
<section><h2>Évolution du sentiment</h2><p class=sous>Part des avis selon le ton du texte, {len(d["mensuel"])} derniers mois</p>{evolution(d["mensuel"])}</section>
<section><h2>Produits les plus recommandés</h2><p class=sous>Au moins 10 avis, note lissée de 4 ou plus, 60 % de textes positifs</p>{classement(d["recommandes"])}</section>
<section><h2>Produits à surveiller</h2><p class=sous>Notes lissées les plus basses, sous 4</p>{classement(d["a_surveiller"])}</section>
<div class=duo><section><h2>Ce que disent les clients satisfaits</h2><p class=sous>Part des avis de 4 ou 5 étoiles qui contiennent le terme</p>{barres_mots(selection_mots(d["mots"], "positif"), "pos")}</section>
<section><h2>Ce que disent les clients mécontents</h2><p class=sous>Part des avis de 1 ou 2 étoiles qui contiennent le terme</p>{barres_mots(selection_mots(d["mots"], "negatif"), "neg")}</section></div>
<section><h2>Qualités et défauts par produit</h2><p class=sous>Termes récurrents des produits les plus commentés</p>{qualites_defauts(d["mots_produits"])}</section>
<div class=duo><section><h2>Le texte confirme-t-il la note ?</h2><p class=sous>Répartition du ton du texte pour chaque note</p>{matrice(d["croisement"])}</section>
<section><h2>Suggestions croisées</h2><p class=sous>Produits aimés par les mêmes clients ; lift de 1 = simple hasard</p>{suggestions}</section></div>
<footer>Rapport généré par sentimazon à partir de l'entrepôt.</footer>
</main><div id=bulle role=status></div><script>{SCRIPT}</script></body></html>
"""


def generer(cfg: Config, categorie: str, entrepot, note: str = "") -> Path:
    chemin = Path(cfg.dossier_rapports) / f"avis-{categorie}.html"
    contenu = construire(lire_donnees(entrepot, categorie), note)
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text(contenu, encoding="utf-8", newline="\n")
    log.info("rapport écrit : %s", chemin)
    return chemin


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Rapport HTML des avis d'une catégorie")
    parser.add_argument("--categorie", action="append", help="catégorie à publier (remplace la configuration)")
    parser.add_argument("--note", default="", help="mention affichée sous le titre à la place de la source")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s - %(message)s")
    try:
        cfg = charger_config()
        entrepot = ouvrir_entrepot(cfg, lecture_seule=True)
        try:
            for categorie in args.categorie or cfg.categories:
                generer(cfg, categorie, entrepot, args.note)
        finally:
            entrepot.fermer()
    except (ConfigError, LoadError) as exc:
        log.error("%s", exc)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

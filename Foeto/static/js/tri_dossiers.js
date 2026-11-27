// Tri des listes de dossiers du hub : « récents » (ordre du serveur), n° croissant, n° décroissant.
// Clé : nombre avant le P (année), puis nombre ENTIER après le P — 99P999 avant 99P1000.
// Un numéro hors format va toujours en fin de liste. Choix gardé par navigateur (localStorage).
const TRI_DOSSIERS_CLE = 'hub-tri-dossiers';

function triDossiersMode() {
    try { return localStorage.getItem(TRI_DOSSIERS_CLE) || 'recent'; } catch (e) { return 'recent'; }
}

function triDossiersChoisir(mode) {
    try { localStorage.setItem(TRI_DOSSIERS_CLE, mode); } catch (e) {}
}

function cleDossier(numero) {
    const m = /^(\d+)\s*P\s*(\d+)/i.exec(numero || '');
    return m ? [parseInt(m[1], 10), parseInt(m[2], 10)] : null;
}

function trierDossiers(cases, mode = triDossiersMode()) {
    if (mode !== 'asc' && mode !== 'desc') return cases;
    const sens = mode === 'desc' ? -1 : 1;
    return [...cases].sort((a, b) => {
        const x = cleDossier(a.numero_dossier), y = cleDossier(b.numero_dossier);
        if (!x || !y) return (!x - !y) || String(a.numero_dossier || '').localeCompare(String(b.numero_dossier || ''));
        return sens * (x[0] - y[0] || x[1] - y[1]);
    });
}

// <select> prêt à poser dans une barre latérale ; `rendu` = appel qui redessine la liste, ex. 'renderCaseList()'.
function triDossiersSelect(rendu) {
    const m = triDossiersMode();
    const opt = (v, l) => `<option value="${v}" ${m === v ? 'selected' : ''}>${l}</option>`;
    return `<select class="tri-dossiers" title="Ordre de la liste" onchange="triDossiersChoisir(this.value); ${rendu}"
        style="width:100%;margin-top:6px;padding:4px 6px;font-size:12px;background:var(--bg2,var(--surface));color:var(--text2,var(--text));border:1px solid var(--border);border-radius:6px">
        ${opt('recent', 'Ordre : modifiés récemment')}${opt('asc', 'Ordre : n° croissant')}${opt('desc', 'Ordre : n° décroissant')}</select>`;
}

if (typeof module !== 'undefined') module.exports = { cleDossier, trierDossiers };

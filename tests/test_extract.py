import gzip
import io
import json

import pytest
import requests

from sentimazon import demo, extract
from sentimazon.config import Config
from sentimazon.stockage import LacGCS, LacLocal, ouvrir_lac, remplacer_dossier


def _gz(chemin, lignes):
    with gzip.open(chemin, "wb") as f:
        f.write(b"\n".join(lignes) + b"\n")
    return chemin


def _lire(chemin):
    with gzip.open(chemin, "rt", encoding="utf-8") as f:
        return [json.loads(l) for l in f]


def _avis(**kw):
    return json.dumps({"rating": 5.0, "title": "Très bien", "text": "ok", "images": ["x"], "asin": "A", "parent_asin": "P",
                       "user_id": "U", "timestamp": 1, "helpful_vote": 0, "verified_purchase": True, **kw}).encode()


class Session:
    """Serveur simulé : adresse -> contenu."""

    def __init__(self, contenus):
        self.contenus, self.appels = contenus, []

    def get(self, url, stream, timeout):
        self.appels.append(url)
        rep = requests.Response()
        rep.status_code = 200 if url in self.contenus else 404
        rep.raw = io.BytesIO(self.contenus.get(url, b""))
        return rep


@pytest.fixture
def cfg(tmp_path):
    return Config(dossier_tampon=tmp_path / "tampon", lac=str(tmp_path / "lac"), url_avis="http://s/a/{categorie}",
                  url_produits="http://s/p/{categorie}")


def test_epuration(tmp_path):
    source = _gz(tmp_path / "s.gz", [_avis(), b"{tronque", b"[1]", b"\xff\xfe", b"", _avis(rating=None), _avis(user_id="")])
    bilan = extract.epurer(source, tmp_path / "d.gz", extract.CHAMPS_AVIS, extract.OBLIGATOIRES_AVIS)
    assert bilan == extract.Bilan(lues=6, conservees=1, illisibles=3, incompletes=2)
    ligne, = _lire(tmp_path / "d.gz")
    assert list(ligne) == extract.CHAMPS_AVIS and ligne["title"] == "Très bien"


def test_limite(tmp_path):
    source = _gz(tmp_path / "s.gz", [_avis()] * 10)
    assert extract.epurer(source, tmp_path / "d.gz", ["rating"], ("rating",), maximum=3).conservees == 3


def test_archive_tronquee(tmp_path):
    source = _gz(tmp_path / "s.gz", [_avis(user_id=str(i)) for i in range(500)])
    source.write_bytes(source.read_bytes()[:-20])
    with pytest.raises(extract.ExtractError, match="corrompue"):
        extract.epurer(source, tmp_path / "d.gz", ["rating"], ("rating",))


def test_categorie_telechargee_une_seule_fois(cfg, tmp_path):
    avis = _gz(tmp_path / "a.gz", [_avis()]).read_bytes()
    produits = _gz(tmp_path / "p.gz", [b'{"parent_asin": "P", "title": "Savon"}']).read_bytes()
    session, lac = Session({"http://s/a/Soin": avis, "http://s/p/Soin": produits}), LacLocal(cfg.lac)
    bilans = extract.extraire_categorie(cfg, "Soin", lac, session)
    assert bilans["avis"].conservees == bilans["produits"].conservees == 1
    assert _lire(tmp_path / "lac/brut/avis/categorie=Soin/avis.jsonl.gz")[0]["parent_asin"] == "P"
    assert extract.extraire_categorie(cfg, "Soin", lac, session) == {"produits": None, "avis": None}
    assert len(session.appels) == 2


def test_categorie_inconnue(cfg):
    with pytest.raises(extract.ExtractError, match="introuvable"):
        extract.extraire_categorie(cfg, "Absente", LacLocal(cfg.lac), Session({}))


def test_demo_deterministe_avec_defauts(cfg, tmp_path):
    fichiers = demo.generer(tmp_path / "d1", nb=1000)
    assert _contenu(fichiers["avis"]) == _contenu(demo.generer(tmp_path / "d2", nb=1000)["avis"])
    bilans = extract.extraire_categorie(cfg, demo.CATEGORIE, LacLocal(cfg.lac), fichiers=fichiers)
    assert bilans["avis"] == extract.Bilan(lues=1015, conservees=1005, illisibles=5, incompletes=5)
    assert bilans["produits"].conservees == len(demo.PRODUITS)


def _contenu(chemin):
    return gzip.decompress(chemin.read_bytes())


def test_lac_gcs(tmp_path):
    """Client GCS simulé en mémoire : seules les méthodes utilisées sont reproduites."""
    objets = {}

    class Blob:
        def __init__(self, cle):
            self.cle = cle

        def exists(self):
            return self.cle in objets

        def upload_from_filename(self, nom):
            objets[self.cle] = open(nom, "rb").read()

        def download_to_filename(self, nom):
            with open(nom, "wb") as f:
                f.write(objets[self.cle])

        def delete(self):
            del objets[self.cle]

        name = property(lambda self: self.cle)

    class Bucket:
        blob = staticmethod(Blob)

        def list_blobs(self, prefix):
            return [Blob(c) for c in objets if c.startswith(prefix)]

    class Client:
        def bucket(self, nom):
            return Bucket()

    f = tmp_path / "f"
    f.write_bytes(b"x")
    lac = ouvrir_lac("gs://mon-lac/", Client())
    assert isinstance(lac, LacGCS) and not lac.existe("a/b")
    assert lac.deposer(f, "a/b") == "gs://mon-lac/a/b"
    assert lac.existe("a/b") and objets == {"a/b": b"x"}
    objets["a/b/vieux.parquet"] = objets["ab/c"] = b"y"
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "part-0.parquet").write_bytes(b"neuf")
    assert remplacer_dossier(lac, tmp_path / "src", "a/b") == lac.lister("a/b") == ["a/b/partie-0000.parquet"]
    assert "ab/c" in objets  # un préfixe voisin n'est pas touché
    assert lac.recuperer("a/b/partie-0000.parquet", tmp_path / "x" / "y").read_bytes() == b"neuf"

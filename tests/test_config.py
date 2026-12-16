import pytest

from sentimazon.config import ConfigError, charger_config


def test_fichier_puis_environnement(tmp_path):
    f = tmp_path / "c.yml"
    f.write_text("categories: [Gift_Cards]\nmax_avis: 10\nlac: gs://un-bucket\n", encoding="utf-8")
    cfg = charger_config(f, env={})
    assert (cfg.categories, cfg.max_avis, cfg.lac) == (["Gift_Cards"], 10, "gs://un-bucket")
    cfg = charger_config(f, env={"CATEGORIES": "All_Beauty, Software", "MAX_AVIS": "5", "LAC": "ici"})
    assert (cfg.categories, cfg.max_avis, cfg.lac) == (["All_Beauty", "Software"], 5, "ici")


def test_configuration_livree_valide():
    assert charger_config(env={}).categories == ["All_Beauty"]


@pytest.mark.parametrize("env", [{"CATEGORIES": "../secret"}, {"MAX_AVIS": "beaucoup"}, {"MAX_AVIS": "-1"}])
def test_valeurs_refusees(tmp_path, env):
    with pytest.raises(ConfigError):
        charger_config(tmp_path / "absent.yml", env=env)


def test_seuil_refuse(tmp_path):
    f = tmp_path / "c.yml"
    f.write_text("seuil_polarite: 2", encoding="utf-8")
    with pytest.raises(ConfigError, match="seuil"):
        charger_config(f, env={})

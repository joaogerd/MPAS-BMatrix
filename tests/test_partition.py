from bmatrix.partition import conversion_yaml


def test_conversion_preserves_science_and_original():
    original = {"background error": {
        "saber central block": {"read": {
            "drivers": {"read local nicas": True, "multivariate strategy": "univariate"},
            "grids": [{"variables": ["t"]}, {"variables": ["ps"]}],
        }},
        "saber outer blocks": [
            {"saber block name": "StdDev", "read": {"model file": "stddev.nc"}},
            {"saber block name": "BUMP_VerticalBalance", "read": {
                "drivers": {"read local sampling": True, "read vertical balance": True},
                "vertical balance": {"vbal": ["unchanged"]},
            }},
        ],
    }}
    result = conversion_yaml(original)["background error"]
    nicas = result["saber central block"]["read"]
    assert nicas["drivers"]["read global nicas"]
    assert nicas["drivers"]["write local nicas"]
    assert not nicas["drivers"]["read local nicas"]
    assert nicas["grids"] == [{"variables": ["t"]}, {"variables": ["ps"]}]
    vbal = result["saber outer blocks"][1]["read"]
    assert vbal["drivers"]["read global sampling"]
    assert vbal["drivers"]["write local sampling"]
    assert vbal["drivers"]["write vertical balance"]
    assert not vbal["drivers"]["compute vertical balance"]
    assert vbal["vertical balance"] == {"vbal": ["unchanged"]}
    assert original["background error"]["saber central block"]["read"]["drivers"]["read local nicas"]

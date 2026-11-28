# Tasa de interés real y brecha cambiaria, 2018-2025

**Pregunta.** ¿La brecha entre el dólar paralelo y el oficial se mueve con la tasa de interés real en pesos? La intuición habitual es que cuando rendir en pesos es poco atractivo (tasa real negativa), la gente se refugia en dólares y la brecha se amplía.

Datos de la base: la tasa real ex ante de la BADLAR (serie derivada de este proyecto: tasa nominal contra la inflación esperada a 12 meses del REM, fórmula de Fisher) y la brecha del dólar blue y del CCL contra el A3500 (ArgentinaDatos, fuente no oficial, y BCRA). Se usan promedios mensuales, de enero de 2018 a diciembre de 2025 (96 meses).

**Resumen.**

- Durante el cepo (septiembre de 2019 a marzo de 2025, 67 meses) la tasa real promedió -11,7 % anual y la brecha del blue 70,5 %. Antes y después, con tasa real positiva (9,4 % y 12,6 %), la brecha promedió 2,3 % y 2,9 %.
- Dentro del cepo, la correlación entre la tasa real y la brecha es de -0,68 en niveles. En variaciones mensuales baja a -0,25.
- En diferencias, la relación del mismo mes es negativa pero explica poco (R² de 0,06 con el blue) y con un mes de rezago desaparece.
- La asociación en niveles está inflada por tendencias compartidas y por el régimen: la brecha es en buena medida un producto del cepo, y la tasa real negativa es un producto de la misma inestabilidad. La caída de la correlación en diferencias es la señal más honesta de lo que queda cuando se saca la tendencia: es negativa y chica.
- Con estos datos no se puede decir que la tasa real "cause" la brecha.

## 1. Datos

Las series son diarias; se promedian por mes. La **tasa real ex ante** es `(1 + BADLAR) / (1 + inflación esperada 12 m) - 1`, en % anual. Usa la expectativa que el REM relevó ese mes, no la inflación que finalmente ocurrió (la fórmula completa está en `docs/ARCHITECTURE.md`, sección 4.7). La **brecha** es `dólar paralelo / A3500 - 1`, en %.


```python
import os, sqlite3, warnings
from pathlib import Path

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.ticker as mtick
import statsmodels.api as sm

warnings.filterwarnings("ignore")
plt.rcParams.update({"figure.dpi": 110, "axes.spines.top": False, "axes.spines.right": False,
                     "axes.grid": True, "grid.alpha": .25, "font.size": 10})

DB = Path(os.environ.get("MACRO_DB", Path.cwd().parent / "data" / "macro.db"))
conn = sqlite3.connect(DB)

def serie(sid):
    q = "SELECT date, value FROM observations WHERE series_id = ? ORDER BY date"
    return pd.read_sql(q, conn, params=(sid,), parse_dates=["date"]).set_index("date")["value"]

mensual = pd.DataFrame({
    "tasa_real": serie("arg-tasa-real-badlar").resample("ME").mean(),
    "brecha_blue": serie("arg-brecha-blue").resample("ME").mean(),
    "brecha_ccl": serie("arg-brecha-ccl").resample("ME").mean(),
}).loc["2018-01":"2025-12"]

# Regímenes (por fecha de calendario, no estimados):
#  - antes del cepo: hasta agosto de 2019
#  - cepo: desde septiembre de 2019 (Decreto 609/2019) hasta marzo de 2025
#  - después: desde abril de 2025 (el 11/04/2025 el BCRA anunció la "Fase 3" con flotación entre bandas)
def regimen(ts):
    if ts < pd.Timestamp("2019-09-01"): return "antes del cepo"
    if ts < pd.Timestamp("2025-04-01"): return "cepo"
    return "después del cepo"

mensual["regimen"] = [regimen(t) for t in mensual.index]
print(f"{len(mensual)} meses; faltantes: {int(mensual.drop(columns='regimen').isna().sum().sum())}")
mensual.drop(columns="regimen").describe().round(1)
```

    96 meses; faltantes: 0





<div>
<style scoped>
    .dataframe tbody tr th:only-of-type {
        vertical-align: middle;
    }

    .dataframe tbody tr th {
        vertical-align: top;
    }

    .dataframe thead th {
        text-align: right;
    }
</style>
<table border="1" class="dataframe">
  <thead>
    <tr style="text-align: right;">
      <th></th>
      <th>tasa_real</th>
      <th>brecha_blue</th>
      <th>brecha_ccl</th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <th>count</th>
      <td>96.0</td>
      <td>96.0</td>
      <td>96.0</td>
    </tr>
    <tr>
      <th>mean</th>
      <td>-5.0</td>
      <td>49.9</td>
      <td>48.6</td>
    </tr>
    <tr>
      <th>std</th>
      <td>13.4</td>
      <td>44.7</td>
      <td>42.6</td>
    </tr>
    <tr>
      <th>min</th>
      <td>-31.4</td>
      <td>0.2</td>
      <td>-0.5</td>
    </tr>
    <tr>
      <th>25%</th>
      <td>-14.7</td>
      <td>3.5</td>
      <td>3.4</td>
    </tr>
    <tr>
      <th>50%</th>
      <td>-6.5</td>
      <td>41.8</td>
      <td>42.3</td>
    </tr>
    <tr>
      <th>75%</th>
      <td>5.2</td>
      <td>86.6</td>
      <td>81.1</td>
    </tr>
    <tr>
      <th>max</th>
      <td>22.4</td>
      <td>178.3</td>
      <td>155.2</td>
    </tr>
  </tbody>
</table>
</div>



## 2. Las dos series


```python
fig, axes = plt.subplots(2, 1, figsize=(10, 6.5), sharex=True)
axes[0].plot(mensual.index, mensual["tasa_real"], color="#2d5db8", lw=1.8)
axes[0].axhline(0, color="gray", lw=.8)
axes[0].set_title("Tasa real ex ante de la BADLAR (% anual, promedio mensual)")
axes[1].plot(mensual.index, mensual["brecha_blue"], color="#d1495b", lw=1.8, label="blue")
axes[1].plot(mensual.index, mensual["brecha_ccl"], color="#e0a030", lw=1.4, label="CCL")
axes[1].set_title("Brecha contra el A3500 (%, promedio mensual)"); axes[1].legend(frameon=False)
for ax in axes:
    ax.axvspan(pd.Timestamp("2019-09-01"), pd.Timestamp("2025-04-01"), color="gray", alpha=.10)
    ax.yaxis.set_major_formatter(mtick.PercentFormatter(decimals=0))
axes[0].text(pd.Timestamp("2019-10-01"), 17, "cepo (sep-2019 a mar-2025)", fontsize=8.5, color="gray")
fig.text(.01, .005, "Fuentes: BCRA, ArgentinaDatos (no oficial), REM. Tasa real y brecha son cálculos propios.", fontsize=8, color="gray")
plt.tight_layout(); plt.show()
```


    
![png](02-tasa-real-y-brecha_files/output_4_0.png)
    


A simple vista las dos series se mueven en sentido contrario durante el cepo: la tasa real cae y la brecha sube hacia 2020 y 2023, y las dos se normalizan a partir de 2024 y, sobre todo, de abril de 2025. Eso es lo que hay que poner a prueba.

## 3. Promedios por régimen


```python
por_regimen = (mensual.groupby("regimen")
               .agg(meses=("tasa_real", "size"), tasa_real=("tasa_real", "mean"),
                    brecha_blue=("brecha_blue", "mean"), brecha_ccl=("brecha_ccl", "mean"))
               .loc[["antes del cepo", "cepo", "después del cepo"]])
por_regimen.round(1)
```




<div>
<style scoped>
    .dataframe tbody tr th:only-of-type {
        vertical-align: middle;
    }

    .dataframe tbody tr th {
        vertical-align: top;
    }

    .dataframe thead th {
        text-align: right;
    }
</style>
<table border="1" class="dataframe">
  <thead>
    <tr style="text-align: right;">
      <th></th>
      <th>meses</th>
      <th>tasa_real</th>
      <th>brecha_blue</th>
      <th>brecha_ccl</th>
    </tr>
    <tr>
      <th>regimen</th>
      <th></th>
      <th></th>
      <th></th>
      <th></th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <th>antes del cepo</th>
      <td>20</td>
      <td>9.4</td>
      <td>2.3</td>
      <td>0.4</td>
    </tr>
    <tr>
      <th>cepo</th>
      <td>67</td>
      <td>-11.7</td>
      <td>70.5</td>
      <td>69.0</td>
    </tr>
    <tr>
      <th>después del cepo</th>
      <td>9</td>
      <td>12.6</td>
      <td>2.9</td>
      <td>4.0</td>
    </tr>
  </tbody>
</table>
</div>



La diferencia entre regímenes es grande: con tasa real positiva (antes y después del cepo) la brecha del blue promedia 2-3 %; durante el cepo, con tasa real negativa, 70 %. Pero el cepo es justamente la restricción que *crea* la brecha: la comparación entre regímenes no aísla el efecto de la tasa. Para eso hay que mirar dentro del régimen.

## 4. Dentro del cepo: niveles y variaciones

Se limita la muestra a septiembre de 2019 a marzo de 2025 y se mira la relación de dos formas: en niveles (brecha contra tasa real del mismo mes) y en primeras diferencias (cambio mensual de cada una). Las series en niveles tienen tendencia y persistencia fuertes, así que una correlación alta en niveles puede ser espuria; las diferencias la sacan.


```python
c = mensual[mensual["regimen"] == "cepo"].drop(columns="regimen")
d = c.diff().dropna()

res = pd.DataFrame({
    "niveles": [c["tasa_real"].corr(c["brecha_blue"]), c["tasa_real"].corr(c["brecha_ccl"])],
    "primeras diferencias": [d["tasa_real"].corr(d["brecha_blue"]), d["tasa_real"].corr(d["brecha_ccl"])],
}, index=["blue", "CCL"])
print(f"Cepo: {len(c)} meses")
display(res.round(2))

fig, axes = plt.subplots(1, 2, figsize=(11, 4))
axes[0].scatter(c["tasa_real"], c["brecha_blue"], c=np.arange(len(c)), cmap="viridis", s=22)
axes[0].set_xlabel("tasa real ex ante (% anual)"); axes[0].set_ylabel("brecha blue (%)")
axes[0].set_title("Niveles (el color va de sep-2019 a mar-2025)")
axes[1].scatter(d["tasa_real"], d["brecha_blue"], color="#2d5db8", s=22)
axes[1].axhline(0, color="gray", lw=.8); axes[1].axvline(0, color="gray", lw=.8)
axes[1].set_xlabel("cambio mensual de la tasa real (pp)"); axes[1].set_ylabel("cambio mensual de la brecha (pp)")
axes[1].set_title("Primeras diferencias")
plt.tight_layout(); plt.show()
```

    Cepo: 67 meses



<div>
<style scoped>
    .dataframe tbody tr th:only-of-type {
        vertical-align: middle;
    }

    .dataframe tbody tr th {
        vertical-align: top;
    }

    .dataframe thead th {
        text-align: right;
    }
</style>
<table border="1" class="dataframe">
  <thead>
    <tr style="text-align: right;">
      <th></th>
      <th>niveles</th>
      <th>primeras diferencias</th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <th>blue</th>
      <td>-0.68</td>
      <td>-0.25</td>
    </tr>
    <tr>
      <th>CCL</th>
      <td>-0.69</td>
      <td>-0.35</td>
    </tr>
  </tbody>
</table>
</div>



    
![png](02-tasa-real-y-brecha_files/output_10_2.png)
    


En niveles la nube tiene pendiente negativa clara y la correlación es de -0,68 con el blue y -0,69 con el CCL. En diferencias la nube se aplana: -0,25 y -0,35. Que baje tanto es la señal de que gran parte de la asociación en niveles viene de que ambas series derivan juntas en el tiempo.

## 5. ¿La tasa real de ayer anticipa la brecha de hoy?

Se prueba con rezagos de la tasa real (en cambios, para evitar la espuriedad de los niveles) y con una regresión de la variación mensual de la brecha sobre la variación rezagada de la tasa real. Errores estándar HAC con 3 rezagos.


```python
filas = []
for k in range(0, 4):
    x = d["tasa_real"].shift(k)
    filas.append({"rezago (meses)": k, "corr. con Δ brecha blue": d["brecha_blue"].corr(x),
                  "corr. con Δ brecha CCL": d["brecha_ccl"].corr(x)})
display(pd.DataFrame(filas).set_index("rezago (meses)").round(2))

def reg(y, k):
    X = sm.add_constant(d["tasa_real"].shift(k).rename("d_tasa_real"))
    dd = pd.concat([d[y], X], axis=1).dropna()
    m = sm.OLS(dd[y], dd[["const", "d_tasa_real"]]).fit(cov_type="HAC", cov_kwds={"maxlags": 3})
    return m

filas = []
for y in ["brecha_blue", "brecha_ccl"]:
    for k in (0, 1):
        m = reg(y, k)
        lo, hi = m.conf_int().loc["d_tasa_real"]
        filas.append({"variable": f"Δ {y}", "rezago": k, "coef.": m.params["d_tasa_real"], "IC95 inf": lo, "IC95 sup": hi,
                      "p-valor": m.pvalues["d_tasa_real"], "R²": m.rsquared, "n": int(m.nobs)})
pd.DataFrame(filas).round(3)
```


<div>
<style scoped>
    .dataframe tbody tr th:only-of-type {
        vertical-align: middle;
    }

    .dataframe tbody tr th {
        vertical-align: top;
    }

    .dataframe thead th {
        text-align: right;
    }
</style>
<table border="1" class="dataframe">
  <thead>
    <tr style="text-align: right;">
      <th></th>
      <th>corr. con Δ brecha blue</th>
      <th>corr. con Δ brecha CCL</th>
    </tr>
    <tr>
      <th>rezago (meses)</th>
      <th></th>
      <th></th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <th>0</th>
      <td>-0.25</td>
      <td>-0.35</td>
    </tr>
    <tr>
      <th>1</th>
      <td>-0.12</td>
      <td>-0.08</td>
    </tr>
    <tr>
      <th>2</th>
      <td>-0.17</td>
      <td>-0.08</td>
    </tr>
    <tr>
      <th>3</th>
      <td>-0.06</td>
      <td>-0.06</td>
    </tr>
  </tbody>
</table>
</div>





<div>
<style scoped>
    .dataframe tbody tr th:only-of-type {
        vertical-align: middle;
    }

    .dataframe tbody tr th {
        vertical-align: top;
    }

    .dataframe thead th {
        text-align: right;
    }
</style>
<table border="1" class="dataframe">
  <thead>
    <tr style="text-align: right;">
      <th></th>
      <th>variable</th>
      <th>rezago</th>
      <th>coef.</th>
      <th>IC95 inf</th>
      <th>IC95 sup</th>
      <th>p-valor</th>
      <th>R²</th>
      <th>n</th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <th>0</th>
      <td>Δ brecha_blue</td>
      <td>0</td>
      <td>-1.340</td>
      <td>-2.137</td>
      <td>-0.543</td>
      <td>0.001</td>
      <td>0.063</td>
      <td>66</td>
    </tr>
    <tr>
      <th>1</th>
      <td>Δ brecha_blue</td>
      <td>1</td>
      <td>-0.633</td>
      <td>-2.655</td>
      <td>1.389</td>
      <td>0.539</td>
      <td>0.014</td>
      <td>65</td>
    </tr>
    <tr>
      <th>2</th>
      <td>Δ brecha_ccl</td>
      <td>0</td>
      <td>-1.485</td>
      <td>-2.220</td>
      <td>-0.750</td>
      <td>0.000</td>
      <td>0.121</td>
      <td>66</td>
    </tr>
    <tr>
      <th>3</th>
      <td>Δ brecha_ccl</td>
      <td>1</td>
      <td>-0.344</td>
      <td>-1.800</td>
      <td>1.112</td>
      <td>0.643</td>
      <td>0.006</td>
      <td>65</td>
    </tr>
  </tbody>
</table>
</div>



El coeficiente del mismo mes es negativo y distinto de cero: con el blue, un punto más de tasa real se asocia con 1,3 puntos menos de brecha (IC 95 %: -2,14 a -0,54) y con el CCL, con 1,5 menos. Pero explica poco (R² de 0,06 y 0,12). Con un mes de rezago el coeficiente baja a -0,63 (blue) y -0,34 (CCL), con intervalos que incluyen el cero (p-valores de 0,54 y 0,64), y las correlaciones con rezago de 1 a 3 meses van de -0,06 a -0,17. No hay evidencia de que la tasa real de un mes anticipe la brecha del siguiente; lo que queda es una relación del mismo mes, que no dice en qué sentido va.

Hay una complicación más: la tasa real está medida con la inflación *esperada* según el REM, y esa expectativa también reacciona a la brecha (cuando el blue sube, los analistas elevan sus proyecciones de inflación). Es decir, la brecha puede estar entrando en el lado izquierdo y en el derecho.

## 6. Conclusiones y límites

Lo que muestran los datos:

1. La brecha fue alta cuando la tasa real fue muy negativa y fue baja cuando fue positiva. Ese contraste entre regímenes es enorme (70 % contra 2-3 % en el blue), pero está dominado por el cepo.
2. Dentro del cepo, la asociación en niveles (-0,68) pierde casi dos tercios de su tamaño al pasar a diferencias (-0,25) y no aparece de forma consistente con rezagos.

Lo que no se puede concluir:

- **Causalidad.** Tasa real y brecha responden a lo mismo: déficit fiscal financiado con emisión, caída de reservas, expectativas de devaluación. La tasa real negativa también es consecuencia de tasas nominales que el BCRA mantenía por debajo de la inflación.
- **Un efecto de política.** No se puede decir cuánto se achicaría la brecha con una tasa real más alta: la muestra no tiene variación exógena de la tasa y el régimen cambia a mitad del período.
- **Precisión.** 67 meses, series persistentes y una expectativa de inflación (REM) que es una mediana de analistas, no la expectativa del público. El dólar blue es una fuente no oficial.

Para ir más lejos habría que modelar la brecha con variables de reservas, riesgo país y expectativas de depreciación, y trabajar con datos diarios alrededor de cambios de tasa puntuales (estudio de eventos).

"""Exact offline sensitivity to shared task signs in four-variant families.

No model, capture, dependency, user data or RNG. Probabilities are conditional
on the stated synthetic null; this is not a production error-rate estimate.
"""

from collections import defaultdict
from fractions import Fraction as Q
import json
from math import comb

G, R = 12, 4
N = G * R
LEVELS = (1, 10)
RHOS = (Q(0), Q(1, 4), Q(1, 2), Q(3, 4), Q(1))
ALPHA = Q(1, 20)
MIN_DROP = Q(1, 20)

def sign_p(loss, gain):
    n = loss + gain
    if n == 0:
        return None
    tail = sum(comb(n,j) for j in range(min(loss,gain)+1))
    return min(Q(1), Q(2*tail, 2**n))

def adverse(loss, gain, overall_loss, total, m):
    # Same two-sided sign p, strict threshold and directional >=5pp effect
    # as the current detector; signs, not inferential effects, are resampled.
    return (loss > gain and sign_p(loss,gain) < ALPHA / m
            and Q(2*overall_loss-total,total) >= MIN_DROP)

def bernoulli_rates(n, m):
    return sum((Q(comb(n,k),2**n) for k in range(n+1) if adverse(k,n-k,k,n,m)), Q())

def cluster_states(rho):
    """Key: variant loss count, count of loss-majority and gain-majority clusters."""
    weights = [(1-rho)*Q(comb(R,j),2**R)+rho*Q(int(j in (0,R)),2) for j in range(R+1)]
    assert sum(weights)==1 and weights==weights[::-1]
    states = {(0,0,0):Q(1)}
    for _ in range(G):
        successors=defaultdict(Q)
        for (l,neg,pos), mass in states.items():
            for k,w in enumerate(weights):
                if w:
                    successors[(l+k,neg+int(2*k>R),pos+int(2*k<R))]+=mass*w
        states=successors
    assert sum(states.values())==1
    assert all(states[(l,neg,pos)]==states[(N-l,pos,neg)] for l,neg,pos in states)
    return states

def summary():
    rows=[]
    for rho in RHOS:
        weights=cluster_states(rho)
        if rho==0:
            for k in range(N+1):
                assert sum(v for (l,_,_),v in weights.items() if l==k)==Q(comb(N,k),2**N)
        if rho==1:
            assert all(l%R==0 and neg+pos==G and l==neg*R for l,neg,pos in weights)
        for family in LEVELS:
            naive=sum((v for (l,_,_),v in weights.items() if adverse(l,N-l,l,N,family)),Q())
            aggregate=sum((v for (l,neg,pos),v in weights.items() if adverse(neg,pos,l,N,family)),Q())
            prereg=bernoulli_rates(G,family)
            assert aggregate <= ALPHA / (2 * family)
            if rho==0:
                assert naive==bernoulli_rates(N,family)
            if rho==1:
                assert aggregate==prereg
            row={"rho":float(rho),"fixed_comparisons":family,
                 "iid_sign_design_effect_ratio":float(1+(R-1)*rho),
                 "naive_variants":{"exact":str(naive),"probability":float(naive)},
                 "preregistered_cluster_representative":{"exact":str(prereg),"probability":float(prereg)},
                 "preregistered_cluster_majority_and_fixed_all_trial_effect":{
                     "exact":str(aggregate),"probability":float(aggregate)}}
            if family>1:
                row["if_independent_comparisons_familywise_false_regression"]={
                    "naive_variants":float(1-(1-naive)**family),
                    "cluster_representative":float(1-(1-prereg)**family),
                    "cluster_majority_and_fixed_effect":float(1-(1-aggregate)**family)}
                row["any_dependence_union_bounds"]={
                    "naive_variants":float(min(1,family*naive)),
                    "cluster_representative":float(min(1,family*prereg)),
                    "cluster_majority_and_fixed_effect":float(min(1,family*aggregate))}
            rows.append(row)
    return rows

def main():
    print(json.dumps({
        "kind": "exact synthetic null calibration",
        "clusters": G,
        "variants_per_cluster": R,
        "null": "Independent families; all their signs share one fair sign with probability rho, otherwise independent fair signs.",
        "alpha_two_sided_for_one_comparison": float(ALPHA),
        "minimum_adverse_pass_rate_change": float(MIN_DROP),
        "preregistered_representative_variant_index": 0,
        "rates": summary(),
    }, indent=2, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()

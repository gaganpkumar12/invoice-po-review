"""Small supervised nearest-neighbor model for invoice header roles.

Fit TF-IDF vectors to labeled header phrases once per worker. Restrict inference to
the five roles in the extraction schema and abstain on weak or ambiguous matches.
"""
from collections import Counter
from math import log, sqrt
import re

EXAMPLES = {
    "supplier": ["supplier", "supplier name", "vendor", "vendor name", "billed by", "seller"],
    "number": ["invoice number", "invoice no", "invoice id", "bill no", "bill number", "invoice ref"],
    "po": ["purchase order", "order ref", "po", "po no", "po number", "purchase order number"],
    "currency": ["currency", "currency code", "invoice currency", "billing currency"],
    "total_cents": ["grand total", "amount due", "invoice total", "total due", "amount payable", "balance due"],
}


def features(text):
    text = " ".join(re.findall("[a-z0-9]+", text.casefold()))
    padded = "^" + text + "$"
    return Counter(["w:" + w for w in text.split()] +
                   [padded[i:i+3] for i in range(len(padded)-2)])


class HeaderModel:
    def __init__(self, examples):
        samples = [(role,features(text)) for role,phrases in examples.items() for text in phrases]
        counts = Counter(key for _,sample in samples for key in sample)
        self.idf = {key:1+log((1+len(samples))/(1+n)) for key,n in counts.items()}
        self.samples = [(role,self.vector(sample)) for role,sample in samples]

    def vector(self, sample):
        weights = {k:n*self.idf.get(k,3) for k,n in sample.items()}
        length = sqrt(sum(n*n for n in weights.values())) or 1
        return {k:n/length for k,n in weights.items()}

    def predict(self, header):
        v = self.vector(features(header))
        scores = Counter()
        for role, sample in self.samples:
            scores[role] = max(scores[role],sum(w*sample.get(k,0) for k,w in v.items()))
        (best,score),(_,second) = scores.most_common(2)
        if score < .65 or score-second < .1:
            return None,score
        return best,min(1.,score)


MODEL = HeaderModel(EXAMPLES)

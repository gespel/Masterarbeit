import argparse
import json
import torch
import uuid
import math
import namer
from sklearn.ensemble import RandomForestClassifier
import pickle
from flow_model.model import AnomalyDetectionNet, QLinear, QReLU

class ModelSerializer:
    def __init__(self):
        print("ModelSerializer initialized!")
        self.model_string = ""

    def quantize(self, value: float, bits: int) -> int:
        scale = 1 << bits
        qmin, qmax = -(1 << bits), (1 << bits) - 1
        return round(max(min(value * scale, qmax), qmin))

    def f32_to_int8(self, value: float) -> int:
        return self.quantize(value, 7)
    
    def f32_to_int16(self, value: float) -> int:
        return self.quantize(value, 15)

    def f32_to_int32(self, value: float) -> int:
        return self.quantize(value, 31)

    def _serialize_random_forest(self, model: RandomForestClassifier) -> str:
        out = {}
        out["type"] = "scikit_random_forest"
        out["name"] = namer.generate(category='__all__', separator='_')
        out["model_def"] = {}
        model_def = out["model_def"]
        model_def["n_estimators"] = model.n_estimators
        model_def["n_features"] = int(model.n_features_in_)
        model_def["max_depth"] = model.max_depth
        model_def["estimators"] = []

        print("Starting serializing a scikit-learn random forest...")
        for estimator in model.estimators_:
            estimator_def = {}
            estimator_def["depth"] = estimator.get_depth()
            estimator_def["n_leaves"] = int(estimator.get_n_leaves())

            decision_tree = estimator.tree_
            estimator_def["tree"] = {}
            tree_def = estimator_def["tree"]
            tree_def["n_nodes"] = decision_tree.node_count
            tree_def["children_left"] = decision_tree.children_left.tolist()
            tree_def["children_right"] = decision_tree.children_right.tolist()
            tree_def["feature"] = decision_tree.feature.tolist()
            iat = {i for i, n in enumerate(model.feature_names_in_) if n.startswith("IAT")}
            tree_def["threshold"] = [
                math.floor(t * 1_000_000) if f in iat else math.floor(t)
                for f, t in zip(decision_tree.feature.tolist(), decision_tree.threshold.tolist())
            ]
            tree_def["value"] = [[1 if v > 0.5 else 0 for v in value[0]] for value in decision_tree.value.tolist()]

            model_def["estimators"].append(estimator_def)

        return json.dumps(out, indent=4)

    def _serialize_torch_neural_network(self, model, data_type: str) -> str:
        out = {}
        print("Starting serializing a pytorch model...")
        out["type"] = "torch_neural_network"
        out["data_type"] = data_type
        out["name"] = namer.generate(category='__all__', separator='_')
        print(model)
        out["model_def"] = {}

        model_def = out["model_def"]
        model_def["layers"] = []
        model_def["weights"] = []
        model_def["biases"] = []

        model_layers = model_def["layers"]
        model_weights = model_def["weights"]
        model_biases = model_def["biases"]

        for name, param in model.named_modules():
            if isinstance(param, torch.nn.Linear):
                print(f"Found Linear layer. {name}")
                model_layers.append((param.in_features, param.out_features))
                layers_weights = []
                layers_biases = []
                for weight_index in range(0, param.weight.numel()):
                    weight = param.weight.view(-1)[weight_index].item()
                    if isinstance(weight, float):
                        if data_type == "int8_t":
                            layers_weights.append(self.f32_to_int8(weight))
                        elif data_type == "int16_t":
                            layers_weights.append(self.f32_to_int16(weight))
                        elif data_type == "int32_t":
                            layers_weights.append(self.f32_to_int32(weight))
                        else:
                            layers_weights.append(weight)
                    else:
                        layers_weights.append(weight)
                    #print(param.weight.view(-1)[weight_index].item())
                for bias_index in range(0, param.bias.numel()):
                    bias = param.bias.view(-1)[bias_index].item()
                    if isinstance(bias, float):
                        if data_type == "int8_t":
                            layers_biases.append(self.f32_to_int8(bias))
                        elif data_type == "int16_t":
                            layers_biases.append(self.f32_to_int16(bias))
                        elif data_type == "int32_t":
                            layers_biases.append(self.f32_to_int32(bias))
                        else:
                            layers_biases.append(bias)
                    else:
                        layers_biases.append(bias)
                model_weights.append(layers_weights)
                model_biases.append(layers_biases)

            elif isinstance(param, torch.nn.ReLU):
                print(f"Found ReLU activation function. {name}")

        linear_layers = [m for m in model.modules() if isinstance(m, torch.nn.Linear)]
        
        if linear_layers[-1].out_features == 1:
            model_def["model_type"] = "binary_classification"
        elif linear_layers[-1].out_features == linear_layers[0].in_features:
            model_def["model_type"] = "autoencoder"
            out["type"] = "torch_autoencoder"

        out["model_def"]["num_layers"] = len(out["model_def"]["layers"])
        
        return json.dumps(out, indent=4)

    def serialize(self, model, data_type: str) -> str:
        out = ""
        if isinstance(model, torch.nn.Module):
            out = self._serialize_torch_neural_network(model, data_type)
        elif isinstance(model, RandomForestClassifier):
            out = self._serialize_random_forest(model)

        self.model_string = out
        print(out)
        return out

    def write_to_file(self, name: str):
        with open(name, "w") as f:
            f.write(self.model_string)

def main():
    import argparse
    
    arg = argparse.ArgumentParser()
    arg.add_argument("model_path", type=str, help="Needed path to model to be serialized")
    arg.add_argument("--data_type", type=str, default="int16_t", help="Data type for weights and biases (int16 or float32)")

    args = arg.parse_args()

    model = None

    if args.model_path.endswith(".pt"):
        model = torch.load(args.model_path, weights_only=False)
    elif args.model_path.endswith(".pickle"):
        with open(args.model_path, "rb") as f:
            model = pickle.load(f)

    if model is not None:
        ms = ModelSerializer()
        ms.serialize(model, args.data_type)
        ms.write_to_file(f"{args.model_path}.json")

if __name__ == "__main__":
    main()
    
